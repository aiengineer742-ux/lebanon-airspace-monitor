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
const markers = new Map(); // hex -> { marker, el, label, contact }

let borderLayer = null;
let lastSnapshot = null;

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

  markers.set(c.hex, { marker, el: elNode, label, contact: c });
}

function renderMap(contacts) {
  const seen = new Set();
  for (const c of contacts) {
    seen.add(c.hex);
    upsertMarker(c);
  }
  for (const [hex, entry] of markers) {
    if (!seen.has(hex)) {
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
    return `<div class="ct" data-hex="${esc(c.hex)}">
      <span class="cs">${esc(c.callsign || c.hex.toUpperCase())}</span>
      <span class="badge ${esc(c.class)}">${esc(c.class)}</span>
      <span class="meta">${esc(c.type || '?')} · ${esc(alt)} · ${esc(gs)} · ${esc(where)}</span>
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
    const why = (e.reasons || []).slice(0, 2).join('; ');
    return `<div class="ev ${esc(e.level)}">
      <div class="row1">
        <span class="cs">${esc(e.callsign || e.hex.toUpperCase())}</span>
        <span class="tm">${fmtTime(e.iso)}</span>
      </div>
      <div class="meta">${esc(e.type || '?')} · ${esc(e.class)} · ${esc(alt)} · ${esc(where)}</div>
      ${why ? `<div class="why">${esc(why)}</div>` : ''}
    </div>`;
  }).join('');
}

function renderBanner(contacts) {
  const banner = el('banner');
  const critical = contacts.filter((c) => c.level === 'CRITICAL');
  const insideMil = contacts.filter((c) => c.inside && (c.class === 'MILITARY' || c.class === 'STATE'));

  if (critical.length) {
    const names = critical.slice(0, 3).map((c) => c.callsign || c.hex.toUpperCase()).join(', ');
    banner.hidden = false;
    banner.textContent = `${critical.length} critical contact${critical.length > 1 ? 's' : ''}: ${names}`;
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

    renderStats(snapshot);
    renderMap(contacts);
    renderContacts(contacts);
    renderEvents(Array.isArray(events) ? events : []);
    renderBanner(contacts);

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

(async function boot() {
  await loadBorder();
  await tick();
  setInterval(tick, REFRESH_MS);
})();
