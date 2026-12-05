# Lebanon Airspace Monitor

A self-updating, read-only airspace monitoring site for Lebanon. It shows live
ADS-B contacts on a dark map, classifies them, scores how close they are to
Lebanese airspace, and keeps a rolling event log. Nothing on the page needs a
click: it polls, re-renders and re-centres on its own.

**What this is:** passive monitoring of public ADS-B broadcasts. It observes and
reports. It does not transmit, jam, spoof, or interfere with any aircraft,
navigation system, or network.

## Architecture

```
GitHub Actions (every 5 min)
        │
        ├─ tools/collector.py  ──►  data/live.json, data/events.json
        │      │
        │      ├─ api.adsb.lol   (public ADS-B, no CORS)
        │      └─ opendata.adsb.fi (public ADS-B, no CORS)
        │
        └─ commits those two files to the `gh-pages` branch
                    │
                    ▼
        GitHub Pages serves site/ + data/  ──►  browser polls every 30 s
```

The feeds do not send CORS headers, so the browser cannot call them directly.
The collector runs server-side in Actions and writes static JSON that Pages
serves from the same origin. That is why the site works with no backend.

## Files

| Path | Purpose |
|---|---|
| `site/index.html` | page shell |
| `site/app.js` | map, markers, panels, polling loop |
| `site/styles.css` | dark UI |
| `site/data/lebanon.geojson` | Lebanon boundary (312-point polygon) |
| `site/data/live.json` | current snapshot (written by the collector) |
| `site/data/events.json` | rolling event log, capped at 400 |
| `tools/geo.py` | pure geometry: point-in-polygon, border distance, bearing |
| `tools/classify.py` | contact parsing, classification, risk scoring |
| `tools/collector.py` | fetch → merge → classify → write JSON |
| `.github/workflows/collect.yml` | the 5-minute schedule |

## Classification

Order of precedence, highest first:

1. `dbFlags & 1` — the feed's own military marker → **MILITARY** (high confidence)
2. ICAO type designator in `MILITARY_TYPE_HINTS` → **MILITARY** (medium)
3. Callsign prefix in `MILITARY_CALLSIGN_PREFIXES` → **STATE** (medium)
4. Emitter category `B6` → **UAV** (high)
5. Emitter category `A7` → **ROTORCRAFT** (high)
6. `dbFlags & 2` → **STATE** (medium)
7. Airline-style callsign (`ABC123`) → **COMMERCIAL** (medium)
8. Anything else with a callsign → **PRIVATE** (low)

A classification is a hint derived from broadcast metadata, not an
identification. `confidence` is shown next to every contact for that reason.

## Projected entry and alerting

For every contact that is outside Lebanon, airborne, and has a track and
groundspeed, the collector walks the current track forward in 2 km steps up to
150 km and records the first point that falls inside the polygon. That gives
`entryLat`, `entryLon`, `entryKm` and `etaMin` (distance divided by groundspeed).

This is dead reckoning on a straight track. It ignores turns, holds and
altitude changes, so it is a projection, not a prediction. The site draws it as
a dashed line from the contact to the projected entry point.

The page alerts on its own, with no clicks:

- a new event of level `ALERT` or `CRITICAL`, or a military/state/UAV contact
  projected to enter within 20 minutes, produces a short tone, a flashing tab
  title and, if permitted, a desktop notification;
- the first page load only seeds the seen-event set, so opening the site never
  fires a siren for history that was already there;
- browsers block audio until the page has had one user gesture. The page arms
  audio and asks for notification permission on the first click or keypress
  anywhere, and the visual alert works before that.

## Optional authenticated source

`re-api.adsb.lol` answers `401 api key required` without a key. The collector
queries it only when `ADSB_API_KEY` is set, sending it as `X-Api-Key`. To enable
it, add a repository secret named `ADSB_API_KEY`; the workflow already passes it
through. Without the secret the two public feeds are used and the source is
skipped with a warning in the run log.

## Risk score (0–100)

| Condition | Points |
|---|---|
| inside Lebanese territory | +45 |
| within 80 km of the border | +20 … +40 (linear) |
| track inbound toward the border (±35°) | +12 |
| MILITARY (high / medium confidence) | +25 / +15 |
| STATE | +8 |
| UAV | +18 |
| emergency squawk | +20 |
| 7500 / 7600 / 7700 | +15 |
| below 3000 ft and airborne | +8 |
| descent faster than 4000 fpm | +6 |
| groundspeed above 480 kt | +4 |

Levels: `NORMAL` < 25 ≤ `WATCH` < 50 ≤ `ALERT` < 75 ≤ `CRITICAL`.

This ranks contacts for attention. It is not a threat assessment and must not
be read as one.

## Run locally

```bash
python3 tools/collector.py --out site/data
python3 -m http.server 12000 --directory site
# open http://localhost:12000
```

Or use the wrapper, which also refreshes the snapshot every 120 s:

```bash
./serve.sh          # port 12000
./serve.sh 12001    # port 12001
```

On the OpenHands work host, port 12000 maps to the `work-1` URL and 12001 to
`work-2`. That URL is a live preview tied to the sandbox: it dies when the
sandbox is paused or deleted. The durable copy is the GitHub Pages deployment
described above.

Offline test against a saved feed response:

```bash
python3 tools/collector.py --out /tmp/out --offline-fixture /tmp/adsb.json
```

## Known limits

- **Coverage.** ADS-B is line-of-sight and volunteer-receiver based. Military
  and state aircraft frequently do not broadcast, or broadcast with position
  disabled. An empty map is not proof of empty airspace.
- **Latency.** GitHub's scheduler is best-effort; runs are often delayed by
  several minutes. The header marks data older than 15 minutes as stale.
- **Rate limits.** adsb.lol allows 500 requests per day per IP; a 5-minute
  schedule uses 288. adsb.fi is queried once per run as a second source.
- **Boundary.** The polygon is a simplified national outline. Border distances
  are approximate and carry no legal meaning.

## Attribution

Data from [adsb.lol](https://adsb.lol) and [adsb.fi](https://adsb.fi), both
public ADS-B aggregators. Basemap tiles by CARTO and OpenStreetMap contributors.
