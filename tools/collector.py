#!/usr/bin/env python3
"""Collect live ADS-B state around Lebanon, classify it, and write the static
JSON the site reads.

Run by GitHub Actions every 2 minutes. Output files:

  site/data/live.json    current snapshot (replaced every run)
  site/data/events.json  rolling event log (appended, capped)

Data sources are public, unauthenticated ADS-B aggregators. They are queried
server-side here because neither sends CORS headers, so a browser cannot call
them directly. Attribution is rendered in the site footer.

Usage:
  python3 tools/collector.py --out site/data
  python3 tools/collector.py --out site/data --offline-fixture /tmp/adsb.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import classify as C  # noqa: E402
import geo  # noqa: E402

# Centre of Lebanon and search radius. 250 NM covers the whole country plus a
# wide approach corridor, which is what the border-distance scoring needs.
CENTER_LAT = 33.85
CENTER_LON = 35.50
RADIUS_NM = 250

# A contact is treated as "closing" when its ground track points at the
# nearest border point within this tolerance.
CLOSING_TOLERANCE_DEG = 35.0
# Contacts further than this from the border are not scored for approach.
APPROACH_KM = 80.0

SOURCES = [
    ("adsb.lol", f"https://api.adsb.lol/v2/point/{CENTER_LAT}/{CENTER_LON}/{RADIUS_NM}", "ac", None),
    ("adsb.fi", f"https://opendata.adsb.fi/api/v2/lat/{CENTER_LAT}/lon/{CENTER_LON}/dist/{RADIUS_NM}", "aircraft", None),
]

# Optional authenticated source. re-api.adsb.lol answers 401 "api key required"
# without a key, so it is only queried when ADSB_API_KEY is set. Set it as a
# repository secret and pass it through the workflow env to enable it.
if os.environ.get("ADSB_API_KEY"):
    SOURCES.append((
        "re-api.adsb.lol",
        f"https://re-api.adsb.lol/?point={CENTER_LAT},{CENTER_LON}&radius={RADIUS_NM}",
        "ac",
        os.environ["ADSB_API_KEY"],
    ))

UA = "lebanon-airspace-monitor/1.0 (+https://github.com/)"
EVENT_CAP = 400
EVENT_MIN_GAP_S = 600  # do not re-log the same contact more often than this


def fetch(url: str, api_key: str | None = None, timeout: int = 25) -> dict | None:
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if api_key:
        headers["X-Api-Key"] = api_key
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            print(f"[warn] {url} -> 401 api key required; source skipped", file=sys.stderr)
        else:
            print(f"[warn] {url} -> HTTP {exc.code}", file=sys.stderr)
        return None
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        print(f"[warn] {url} -> {exc}", file=sys.stderr)
        return None


def load_ring(border_path: Path) -> list[geo.Point]:
    fc = json.loads(border_path.read_text())
    return geo.outer_ring(fc)


def build_snapshot(raw_by_source: dict[str, list[dict]], ring: list[geo.Point],
                   now: datetime) -> list[C.Contact]:
    merged: dict[str, C.Contact] = {}
    for source, records in raw_by_source.items():
        for raw in records:
            c = C.parse_contact(raw, source)
            if c is None or not c.hex:
                continue
            prev = merged.get(c.hex)
            # Prefer the record with the freshest position.
            if prev is None or c.seen_pos_s < prev.seen_pos_s:
                merged[c.hex] = c

    contacts = list(merged.values())
    for c in contacts:
        c.inside = geo.point_in_polygon(c.lon, c.lat, ring)
        c.border_distance_m = geo.distance_to_border_m(c.lon, c.lat, ring)
        if c.track_deg is not None:
            nlon, nlat = geo.nearest_border_point(c.lon, c.lat, ring)
            to_border = geo.bearing_deg(c.lat, c.lon, nlat, nlon)
            c.closing = geo.angle_diff(c.track_deg, to_border) <= CLOSING_TOLERANCE_DEG
        C.classify(c)
        C.score(c, APPROACH_KM)
        C.project_entry(c, ring, geo)

    contacts.sort(key=lambda x: (-x.risk_score, x.border_distance_m))
    return contacts


def update_events(events_path: Path, contacts: list[C.Contact], now: datetime) -> list[dict]:
    try:
        events = json.loads(events_path.read_text())
        if not isinstance(events, list):
            events = []
    except (FileNotFoundError, ValueError):
        events = []

    last_seen: dict[str, float] = {}
    for ev in events:
        if isinstance(ev, dict) and "hex" in ev and "t" in ev:
            last_seen[ev["hex"]] = max(last_seen.get(ev["hex"], 0.0), float(ev["t"]))

    now_ts = now.timestamp()
    new_events = []
    for c in contacts:
        projected = (c.eta_min is not None and c.eta_min <= 20.0
                     and c.classification in ("MILITARY", "STATE", "UAV"))
        if c.risk_level not in ("ALERT", "CRITICAL") and not projected:
            continue
        if now_ts - last_seen.get(c.hex, 0.0) < EVENT_MIN_GAP_S:
            continue
        reasons = list(c.reasons)
        if projected:
            reasons.insert(0, f"projected entry in {c.eta_min:.0f} min")
        new_events.append({
            "t": now_ts,
            "iso": now.isoformat(timespec="seconds"),
            "hex": c.hex,
            "callsign": c.callsign,
            "type": c.type_code,
            "class": c.classification,
            "level": c.risk_level,
            "risk": c.risk_score,
            "inside": c.inside,
            "borderKm": round(c.border_distance_m / 1000.0, 1),
            "lat": round(c.lat, 5),
            "lon": round(c.lon, 5),
            "alt": None if c.alt_ft is None else int(round(c.alt_ft)),
            "etaMin": None if c.eta_min is None else round(c.eta_min, 1),
            "entryLat": None if c.entry_lat is None else round(c.entry_lat, 5),
            "entryLon": None if c.entry_lon is None else round(c.entry_lon, 5),
            "reasons": reasons[:4],
        })

    events.extend(new_events)
    events.sort(key=lambda e: e.get("t", 0), reverse=True)
    events = events[:EVENT_CAP]
    events_path.write_text(json.dumps(events, indent=1) + "\n")
    return new_events


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="site/data")
    ap.add_argument("--border", help="Lebanon boundary GeoJSON (default: <repo>/site/data/lebanon.geojson)")
    ap.add_argument("--offline-fixture", help="read one raw feed file instead of the network")
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    border = Path(args.border) if args.border else (
        Path(__file__).resolve().parent.parent / "site" / "data" / "lebanon.geojson"
    )
    ring = load_ring(border)

    raw_by_source: dict[str, list[dict]] = {}
    if args.offline_fixture:
        payload = json.loads(Path(args.offline_fixture).read_text())
        raw_by_source["fixture"] = payload.get("ac") or payload.get("aircraft") or []
    else:
        for name, url, key, api_key in SOURCES:
            payload = fetch(url, api_key)
            if payload:
                raw_by_source[name] = payload.get(key) or []

    if not raw_by_source:
        print("[error] every source failed; leaving previous snapshot in place", file=sys.stderr)
        return 1

    now = datetime.now(timezone.utc)
    contacts = build_snapshot(raw_by_source, ring, now)

    inside = [c for c in contacts if c.inside]
    military = [c for c in contacts if c.classification == "MILITARY"]
    alerts = [c for c in contacts if c.risk_level in ("ALERT", "CRITICAL")]

    snapshot = {
        "generatedAt": now.isoformat(timespec="seconds"),
        "generatedAtUnix": int(now.timestamp()),
        "center": {"lat": CENTER_LAT, "lon": CENTER_LON},
        "radiusNm": RADIUS_NM,
        "sources": sorted(raw_by_source.keys()),
        "counts": {
            "total": len(contacts),
            "inside": len(inside),
            "military": len(military),
            "alerts": len(alerts),
        },
        "contacts": [c.to_dict() for c in contacts],
    }
    (out / "live.json").write_text(json.dumps(snapshot, separators=(",", ":")) + "\n")

    new_events = update_events(out / "events.json", contacts, now)

    print(json.dumps({
        "generatedAt": snapshot["generatedAt"],
        "sources": snapshot["sources"],
        "counts": snapshot["counts"],
        "newEvents": len(new_events),
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
