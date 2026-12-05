/* Lebanon Airspace Monitor — front end.
 *
 * Reads two static files written by tools/collector.py:
 *   data/live.json    current snapshot
 *   data/events.json  rolling event log
 *
 * No user interaction is required: the page polls, re-renders and re-centres
 * on its own. Clicking a contact is an optional convenience only.
 */
'use strict';

const REFRESH_MS = 30_000;
const STALE_AFTER_S = 15 * 60;
const LEBANON_CENTER = [33.85, 35.5];

const LEVEL_COLOR = {
  NORMAL: '#4ea1ff',
  WATCH: '#ffd166',
  ALERT: '#ff8c42',
  CRITICAL: '#ff4d5e',
};

const map = L.map('map', {
  center: LEBANON_CENTER,
  zoom: 8,
  zoomControl: true,
  attributionControl: true,
  worldCopyJump: false,
  preferCanvas: true,
});

L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', {
  subdomains: 'abcd',
  maxZoom: 18,
  attribution: '&copy; OpenStreetMap contributors &copy; CARTO',
}).addTo(map);

const aircraftLayer = L.layerGroup().addTo(map);
const projectionLayer = L.layerGroup().addTo(map);
const markers = new Map(); // hex -> { marker, el, label, contact, line }

let borderLayer = null;
let lastSnapshot = null;
let seenEventKeys = new Set();
let firstEventLoad = true;
let alertAudioCtx = null;
let titleFlashTimer = null;
const baseTitle = document.title;

/* ---------- helpers ---------- */

function el(id) { return document.getElementById(id); }

function fmtTime(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '–';
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function fmtAge(seconds) {
  if (seconds < 60) return `${Math.round(seconds)}s ago`;
  return `${Math.round(seconds / 60)}m ago`;
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

function aircraftSvg(color, inside) {
  // Simple top-down airliner silhouette, nose pointing up (north) at 0°.
  const stroke = inside ? '#2ee6a8' : 'rgba(0,0,0,.55)';
  return `<svg viewBox="0 0 24 24" aria-hidden="true">
    <path d="M12 1.6 L13.6 8.4 L22 12.6 L22 14.4 L13.6 12.4 L13.6 18.2 L16.4 20.2 L16.4 21.8 L12 20.6 L7.6 21.8 L7.6 20.2 L10.4 18.2 L10.4 12.4 L2 14.4 L2 12.6 L10.4 8.4 Z"
      fill="${color}" stroke="${stroke}" stroke-width="0.7" stroke-linejoin="round"/>
  </svg>`;
}

/* ---------- map rendering ---------- */

async function loadBorder() {
  if (borderLayer) return;
  try {
    const res = await fetch('data/lebanon.geojson', { cache: 'no-cache' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const geo = await res.json();
    borderLayer = L.geoJSON(geo, {
      style: {
        color: '#2ee6a8',
        weight: 2,
        opacity: 0.9,
        fillColor: '#2ee6a8',
        fillOpacity: 0.06,
        dashArray: '6 4',
      },
      interactive: false,
    }).addTo(map);
  } catch (err) {
    console.warn('border load failed', err);
  }
}

function upsertMarker(c) {
  const color = LEVEL_COLOR[c.level] || LEVEL_COLOR.NORMAL;
  const existing = markers.get(c.hex);

  if (existing) {
    existing.el.innerHTML = aircraftSvg(color, c.inside);
    existing.el.style.transform = `rotate(${c.track ?? 0}deg)`;
    existing.el.classList.toggle('inside', !!c.inside);
    existing.marker.setLatLng([c.lat, c.lon]);
    existing.label.textContent = c.callsign || c.hex.toUpperCase();
    existing.contact = c;
    updateProjection(existing, c, color);
    return;
  }

  const icon = L.divIcon({
    className: 'ac-wrap',
    html: `<div class="ac${c.inside ? ' inside' : ''}" style="transform:rotate(${c.track ?? 0}deg)">${aircraftSvg(color, c.inside)}</div>`,
    iconSize: [18, 18],
    iconAnchor: [9, 9],
  });

  const marker = L.marker([c.lat, c.lon], {
    icon,
    keyboard: false,
    riseOnHover: true,
    title: `${c.callsign || c.hex} · ${c.type || '?'} · ${c.class}`,
  }).addTo(aircraftLayer);

  const elNode = marker.getElement()?.querySelector('.ac');
  const label = document.createElement('div');
  label.className = 'ac-label';
  label.textContent = c.callsign || c.hex.toUpperCase();
  marker.getElement()?.appendChild(label);

  marker.on('click', () => {
    map.setView([c.lat, c.lon], Math.max(map.getZoom(), 9), { animate: true });
  });

  const entry = { marker, el: elNode, label, contact: c, line: null };
  markers.set(c.hex, entry);
  updateProjection(entry, c, color);
}

/* Projected entry: a dashed line from the contact to the point where its
 * current track would cross into Lebanon, drawn only for contacts that are
 * outside and have a computed entry point. */
function updateProjection(entry, c, color) {
  const hasEntry = !c.inside && c.entryLat != null && c.entryLon != null;
  if (!hasEntry) {
    if (entry.line) { entry.line.remove(); entry.line = null; }
    return;
  }
  const latlngs = [[c.lat, c.lon], [c.entryLat, c.entryLon]];
  if (entry.line) {
    entry.line.setLatLngs(latlngs);
    entry.line.setStyle({ color });
  } else {
    entry.line = L.polyline(latlngs, {
      color,
      weight: 1.5,
      opacity: 0.55,
      dashArray: '4 5',
      interactive: false,
    }).addTo(projectionLayer);
  }
}

function renderMap(contacts) {
  const seen = new Set();
  for (const c of contacts) {
    seen.add(c.hex);
    upsertMarker(c);
  }
  for (const [hex, entry] of markers) {
    if (!seen.has(hex)) {
      if (entry.line) entry.line.remove();
      entry.marker.remove();
      markers.delete(hex);
    }
  }
}

/* ---------- side panels ---------- */

function renderStats(snapshot) {
  const c = snapshot.counts || {};
  el('statTotal').textContent = c.total ?? '–';
  el('statInside').textContent = c.inside ?? '–';
  el('statMil').textContent = c.military ?? '–';
  el('statAlerts').textContent = c.alerts ?? '–';
  el('statTime').textContent = fmtTime(snapshot.generatedAt);
}

function renderContacts(contacts) {
  const box = el('contacts');
  const top = contacts
    .filter((c) => c.risk > 0)
    .slice(0, 40);

  if (!top.length) {
    box.innerHTML = '<p class="muted">No scored contacts in range.</p>';
    return;
  }

  box.innerHTML = top.map((c) => {
    const alt = c.onGround ? 'ground' : (c.alt == null ? 'alt ?' : `${c.alt.toLocaleString()} ft`);
    const gs = c.gs == null ? '–' : `${Math.round(c.gs)} kt`;
    const where = c.inside ? 'inside Lebanon' : `${c.borderKm} km from border`;
    const eta = (c.etaMin != null && !c.inside)
      ? ` · entry in ${c.etaMin < 1 ? '<1' : Math.round(c.etaMin)} min`
      : '';
    return `<div class="ct" data-hex="${esc(c.hex)}">
      <span class="cs">${esc(c.callsign || c.hex.toUpperCase())}</span>
      <span class="badge ${esc(c.class)}">${esc(c.class)}</span>
      <span class="meta">${esc(c.type || '?')} · ${esc(alt)} · ${esc(gs)} · ${esc(where)}${esc(eta)}</span>
      <span class="meta"><span class="lvl ${esc(c.level)}">${esc(c.level)}</span> · risk ${c.risk} · ${esc(c.confidence)} confidence</span>
    </div>`;
  }).join('');

  box.querySelectorAll('.ct').forEach((node) => {
    node.addEventListener('click', () => {
      const entry = markers.get(node.dataset.hex);
      if (entry) map.setView(entry.marker.getLatLng(), Math.max(map.getZoom(), 9), { animate: true });
    });
  });
}

function renderEvents(events) {
  const box = el('events');
  if (!events.length) {
    box.innerHTML = '<p class="muted">No alert-level events logged yet.</p>';
    return;
  }
  box.innerHTML = events.slice(0, 60).map((e) => {
    const alt = e.alt == null ? 'alt ?' : `${e.alt.toLocaleString()} ft`;
    const where = e.inside ? 'inside Lebanon' : `${e.borderKm} km from border`;
    const eta = (e.etaMin != null && !e.inside) ? ` · entry in ${Math.round(e.etaMin)} min` : '';
    const why = (e.reasons || []).slice(0, 2).join('; ');
    return `<div class="ev ${esc(e.level)}">
      <div class="row1">
        <span class="cs">${esc(e.callsign || e.hex.toUpperCase())}</span>
        <span class="tm">${fmtTime(e.iso)}</span>
      </div>
      <div class="meta">${esc(e.type || '?')} · ${esc(e.class)} · ${esc(alt)} · ${esc(where)}${esc(eta)}</div>
      ${why ? `<div class="why">${esc(why)}</div>` : ''}
    </div>`;
  }).join('');
}

/* ---------- alerting ---------- */

/* Browsers block audio until the page has had a user gesture. We try on every
 * new alert; if the context is still suspended the visual alert and the title
 * flash still fire, so nothing is silently lost. */
function beep(level) {
  try {
    if (!alertAudioCtx) {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      alertAudioCtx = new Ctx();
    }
    if (alertAudioCtx.state === 'suspended') alertAudioCtx.resume();
    const now = alertAudioCtx.currentTime;
    const osc = alertAudioCtx.createOscillator();
    const gain = alertAudioCtx.createGain();
    osc.type = 'square';
    osc.frequency.setValueAtTime(level === 'CRITICAL' ? 880 : 620, now);
    if (level === 'CRITICAL') {
      osc.frequency.setValueAtTime(660, now + 0.14);
      osc.frequency.setValueAtTime(880, now + 0.28);
    }
    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.exponentialRampToValueAtTime(0.12, now + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.45);
    osc.connect(gain).connect(alertAudioCtx.destination);
    osc.start(now);
    osc.stop(now + 0.5);
  } catch (err) {
    console.warn('audio blocked', err);
  }
}

function flashTitle(text) {
  if (titleFlashTimer) return;
  let on = false;
  titleFlashTimer = setInterval(() => {
    document.title = on ? baseTitle : text;
    on = !on;
  }, 900);
  setTimeout(() => {
    clearInterval(titleFlashTimer);
    titleFlashTimer = null;
    document.title = baseTitle;
  }, 20_000);
}

function notify(ev) {
  if (!('Notification' in window) || Notification.permission !== 'granted') return;
  const name = ev.callsign || ev.hex.toUpperCase();
  const where = ev.inside ? 'inside Lebanon' : `${ev.borderKm} km from border`;
  try {
    new Notification(`${ev.level}: ${name}`, {
      body: `${ev.class} · ${ev.type || '?'} · ${where}`,
      tag: ev.hex,
      silent: true,
    });
  } catch (err) {
    console.warn('notification failed', err);
  }
}

/* New events are detected by (hex, timestamp) so a re-render never re-alerts.
 * The first load only seeds the set: opening the page must not fire a siren
 * for history that was already there. */
function handleNewEvents(events) {
  const fresh = [];
  for (const ev of events) {
    const key = `${ev.hex}@${ev.t}`;
    if (!seenEventKeys.has(key)) {
      seenEventKeys.add(key);
      if (!firstEventLoad) fresh.push(ev);
    }
  }
  firstEventLoad = false;
  if (!fresh.length) return;

  const worst = fresh.some((e) => e.level === 'CRITICAL') ? 'CRITICAL' : 'ALERT';
  beep(worst);
  const names = fresh.slice(0, 2).map((e) => e.callsign || e.hex.toUpperCase()).join(', ');
  flashTitle(`⚠ ${fresh.length} new ${worst}`);
  for (const ev of fresh.slice(0, 3)) notify(ev);
  console.info('new alerts', names);
}

function renderBanner(contacts) {
  const banner = el('banner');
  const critical = contacts.filter((c) => c.level === 'CRITICAL');
  const insideMil = contacts.filter((c) => c.inside && (c.class === 'MILITARY' || c.class === 'STATE'));
  const projected = contacts
    .filter((c) => !c.inside && c.etaMin != null && c.etaMin <= 20
      && (c.class === 'MILITARY' || c.class === 'STATE' || c.class === 'UAV'))
    .sort((a, b) => a.etaMin - b.etaMin);

  if (critical.length) {
    const names = critical.slice(0, 3).map((c) => c.callsign || c.hex.toUpperCase()).join(', ');
    banner.hidden = false;
    banner.textContent = `${critical.length} critical contact${critical.length > 1 ? 's' : ''}: ${names}`;
  } else if (projected.length) {
    const p = projected[0];
    banner.hidden = false;
    banner.textContent = `${p.callsign || p.hex.toUpperCase()} (${p.class}) projected to enter Lebanese airspace in ${Math.round(p.etaMin)} min`;
  } else if (insideMil.length) {
    banner.hidden = false;
    banner.textContent = `${insideMil.length} military/state contact${insideMil.length > 1 ? 's' : ''} inside Lebanese airspace`;
  } else {
    banner.hidden = true;
  }
}

function setStatus(kind, text) {
  const dot = el('statusDot');
  dot.className = `dot ${kind}`;
  if (text) el('footMeta').textContent = text;
}

/* ---------- data loop ---------- */

async function fetchJson(path) {
  const res = await fetch(`${path}?t=${Date.now()}`, { cache: 'no-store' });
  if (!res.ok) throw new Error(`${path}: HTTP ${res.status}`);
  return res.json();
}

async function tick() {
  try {
    const [snapshot, events] = await Promise.all([
      fetchJson('data/live.json'),
      fetchJson('data/events.json').catch(() => []),
    ]);

    lastSnapshot = snapshot;
    const contacts = Array.isArray(snapshot.contacts) ? snapshot.contacts : [];
    const eventList = Array.isArray(events) ? events : [];

    renderStats(snapshot);
    renderMap(contacts);
    renderContacts(contacts);
    renderEvents(eventList);
    renderBanner(contacts);
    handleNewEvents(eventList);

    const ageS = (Date.now() - new Date(snapshot.generatedAt).getTime()) / 1000;
    if (ageS > STALE_AFTER_S) {
      setStatus('stale', `Data is ${fmtAge(ageS)} old — collector may be paused.`);
    } else {
      setStatus('live', `Snapshot ${fmtTime(snapshot.generatedAt)} · ${contacts.length} contacts · sources: ${(snapshot.sources || []).join(', ')}`);
    }
  } catch (err) {
    console.error(err);
    setStatus('dead', `Feed unavailable: ${err.message}`);
  }
}

/* ---------- boot ---------- */

/* Audio and desktop notifications both need a user gesture once per origin.
 * We arm them on the first interaction anywhere on the page, so the operator
 * does not have to find a button. Until then the visual alert still works. */
function armAlerts() {
  if (alertAudioCtx && alertAudioCtx.state === 'running') return;
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (Ctx && !alertAudioCtx) alertAudioCtx = new Ctx();
    if (alertAudioCtx && alertAudioCtx.state === 'suspended') alertAudioCtx.resume();
  } catch (err) {
    console.warn('audio arm failed', err);
  }
  if ('Notification' in window && Notification.permission === 'default') {
    Notification.requestPermission().catch(() => {});
  }
}

(async function boot() {
  await loadBorder();
  await tick();
  setInterval(tick, REFRESH_MS);

  const arm = () => {
    armAlerts();
    el('hint')?.classList.add('gone');
  };
  window.addEventListener('pointerdown', arm, { once: true });
  window.addEventListener('keydown', arm, { once: true });
  window.addEventListener('touchstart', arm, { once: true, passive: true });
})();
