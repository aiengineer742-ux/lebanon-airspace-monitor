"""Contact classification and risk scoring.

Everything here is derived from fields that the ADS-B feed actually carries.
Nothing is guessed about a specific airframe beyond what the feed states.

Field provenance (adsb.lol / adsb.fi v2 schema, verified against live responses):
  hex        ICAO 24-bit address, lowercase hex string
  flight     callsign, space padded
  t          ICAO type designator
  desc       type description (adsb.fi only)
  category   ADS-B emitter category, e.g. "A3"
  dbFlags    bitfield: 1=military, 2=interesting, 4=PIA, 8=LADD
  alt_baro   barometric altitude, feet, or the string "ground"
  gs         ground speed, knots
  track      ground track, degrees true
  squawk     Mode A code
  emergency  "none" | "general" | "lifeguard" | "minfuel" | "nordo" | "unlawful" | "downed"
  seen_pos   seconds since last position update
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# ADS-B emitter categories that are not fixed-wing airliners.
CATEGORY_LABEL = {
    "A1": "light aircraft",
    "A2": "small aircraft",
    "A3": "large aircraft",
    "A4": "high-vortex large",
    "A5": "heavy",
    "A6": "high performance",
    "A7": "rotorcraft",
    "B1": "glider",
    "B2": "lighter-than-air",
    "B3": "parachutist",
    "B4": "ultralight",
    "B6": "UAV",
    "B7": "space vehicle",
    "C1": "surface emergency vehicle",
    "C2": "surface service vehicle",
    "C3": "point obstacle",
    "C4": "cluster obstacle",
    "C5": "line obstacle",
}

# Type designators that are used almost exclusively by state or military
# operators. A match here is a *hint*, not proof: the feed's dbFlags bit is
# the authoritative military marker and always outranks this list.
MILITARY_TYPE_HINTS = {
    "C130", "C30J", "C17", "C5M", "C5", "C40", "C37", "C32", "C27J", "C295",
    "A400", "KC10", "KC46", "KC35", "K35R", "K35E", "E3TF", "E3CF", "E6",
    "E8", "RC135", "R135", "U2", "P8", "P3", "P1", "MQ9", "MQ1", "RQ4",
    "B52", "B1", "B2", "B21", "F16", "F15", "F18", "F35", "F22", "F5",
    "A10", "AV8B", "EA18", "EF18", "V22", "CH47", "UH60", "AH64", "MH60",
    "H60", "H64", "H47", "NH90", "EH10", "C160", "CN35", "AN12", "AN26",
    "IL76", "IL78", "SU24", "SU25", "SU27", "SU30", "SU34", "SU35", "MIG29",
    "MIG31", "TU95", "TU160", "TU22", "Y20", "J10", "J11", "J16", "KJ500",
}

# Callsign prefixes used by military / state transport and tanker flights.
# These are the standard ICAO three-letter telephony designators.
MILITARY_CALLSIGN_PREFIXES = {
    "RCH", "RRR", "CFC", "IAM", "GAF", "FAF", "BAF", "NAF", "HAF", "PLF",
    "SVF", "TUAF", "HUF", "AUS", "ASY", "CEF", "DUKE", "HERKY", "REACH",
    "TITAN", "SPAR", "SAM", "VENUS", "EXEC", "BOXER", "MAGMA", "ASCOT",
    "QID", "TARTAN", "NATO", "AWACS", "MAGIC", "DARK", "VIPER", "HAWK",
}

# Squawk codes with a fixed meaning.
SQUAWK_MEANING = {
    "7500": "unlawful interference",
    "7600": "radio failure",
    "7700": "general emergency",
}

EMERGENCY_MEANING = {
    "general": "general emergency",
    "lifeguard": "medical / lifeguard",
    "minfuel": "minimum fuel",
    "nordo": "radio failure",
    "unlawful": "unlawful interference",
    "downed": "aircraft down",
}

RISK_LEVELS = ("NORMAL", "WATCH", "ALERT", "CRITICAL")


@dataclass
class Contact:
    hex: str
    callsign: str
    type_code: str
    type_desc: str
    category: str
    lat: float
    lon: float
    alt_ft: float | None
    on_ground: bool
    gs_kt: float | None
    track_deg: float | None
    vertical_rate_fpm: float | None
    squawk: str
    emergency: str
    seen_pos_s: float
    db_flags: int
    source: str

    # derived
    inside: bool = False
    border_distance_m: float = 0.0
    closing: bool = False
    classification: str = "UNKNOWN"
    classification_confidence: str = "low"
    risk_score: int = 0
    risk_level: str = "NORMAL"
    reasons: list[str] = field(default_factory=list)
    eta_min: float | None = None
    entry_lat: float | None = None
    entry_lon: float | None = None
    entry_km: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "hex": self.hex,
            "callsign": self.callsign,
            "type": self.type_code,
            "desc": self.type_desc,
            "category": self.category,
            "categoryLabel": CATEGORY_LABEL.get(self.category, ""),
            "lat": round(self.lat, 5),
            "lon": round(self.lon, 5),
            "alt": None if self.alt_ft is None else int(round(self.alt_ft)),
            "onGround": self.on_ground,
            "gs": None if self.gs_kt is None else round(self.gs_kt, 1),
            "track": None if self.track_deg is None else round(self.track_deg, 1),
            "vs": None if self.vertical_rate_fpm is None else int(self.vertical_rate_fpm),
            "squawk": self.squawk,
            "emergency": self.emergency,
            "age": round(self.seen_pos_s, 1),
            "inside": self.inside,
            "borderKm": round(self.border_distance_m / 1000.0, 1),
            "closing": self.closing,
            "class": self.classification,
            "confidence": self.classification_confidence,
            "risk": self.risk_score,
            "level": self.risk_level,
            "reasons": self.reasons,
            "etaMin": None if self.eta_min is None else round(self.eta_min, 1),
            "entryLat": None if self.entry_lat is None else round(self.entry_lat, 5),
            "entryLon": None if self.entry_lon is None else round(self.entry_lon, 5),
            "entryKm": None if self.entry_km is None else round(self.entry_km, 1),
            "source": self.source,
        }


def _num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def parse_contact(raw: dict, source: str) -> Contact | None:
    """Build a Contact from one feed record. Returns None when the record
    cannot be placed on the map or is too stale to be meaningful."""
    lat = _num(raw.get("lat"))
    lon = _num(raw.get("lon"))
    if lat is None or lon is None:
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None

    seen = _num(raw.get("seen_pos"))
    if seen is None:
        seen = _num(raw.get("seen")) or 0.0
    if seen > 60.0:
        return None

    alt_raw = raw.get("alt_baro")
    on_ground = alt_raw == "ground"
    alt_ft = None if on_ground else _num(alt_raw)

    vs = _num(raw.get("baro_rate"))
    if vs is None:
        vs = _num(raw.get("geom_rate"))

    callsign = str(raw.get("flight") or "").strip()
    squawk = str(raw.get("squawk") or "").strip()
    emergency = str(raw.get("emergency") or "none").strip().lower()

    return Contact(
        hex=str(raw.get("hex") or "").lower(),
        callsign=callsign,
        type_code=str(raw.get("t") or "").strip().upper(),
        type_desc=str(raw.get("desc") or "").strip(),
        category=str(raw.get("category") or "").strip().upper(),
        lat=lat,
        lon=lon,
        alt_ft=alt_ft,
        on_ground=on_ground,
        gs_kt=_num(raw.get("gs")),
        track_deg=_num(raw.get("track")),
        vertical_rate_fpm=vs,
        squawk=squawk,
        emergency=emergency,
        seen_pos_s=seen,
        db_flags=int(_num(raw.get("dbFlags")) or 0),
        source=source,
    )


def classify(c: Contact) -> None:
    """Assign classification and confidence. Order matters: the feed's own
    military flag wins, then unambiguous type hints, then callsign prefixes."""
    if c.db_flags & 1:
        c.classification = "MILITARY"
        c.classification_confidence = "high"
        c.reasons.append("feed database flags this airframe as military")
        return
    if c.type_code in MILITARY_TYPE_HINTS:
        c.classification = "MILITARY"
        c.classification_confidence = "medium"
        c.reasons.append(f"type {c.type_code} is a military designator")
        return
    prefix = c.callsign[:3].upper()
    if prefix in MILITARY_CALLSIGN_PREFIXES:
        c.classification = "STATE"
        c.classification_confidence = "medium"
        c.reasons.append(f"callsign prefix {prefix} is a state/military designator")
        return
    if c.category == "B6":
        c.classification = "UAV"
        c.classification_confidence = "high"
        c.reasons.append("emitter category B6 (unmanned)")
        return
    if c.category == "A7":
        c.classification = "ROTORCRAFT"
        c.classification_confidence = "high"
        return
    if c.db_flags & 2:
        c.classification = "STATE"
        c.classification_confidence = "medium"
        c.reasons.append("feed database flags this airframe as notable")
        return
    if c.callsign and c.callsign[:3].isalpha() and c.callsign[3:].strip().isdigit():
        c.classification = "COMMERCIAL"
        c.classification_confidence = "medium"
        return
    if c.callsign:
        c.classification = "PRIVATE"
        c.classification_confidence = "low"
        return
    c.classification = "UNKNOWN"
    c.classification_confidence = "low"


def score(c: Contact, approach_km: float) -> None:
    """Risk score 0..100. This is a *monitoring* heuristic, not a threat
    assessment: it ranks contacts for attention, nothing more."""
    s = 0
    reasons = c.reasons

    if c.inside:
        s += 45
        reasons.append("position is inside Lebanese territory")
    else:
        if c.border_distance_m <= approach_km * 1000.0:
            # Closer to the border scores higher, linearly.
            frac = 1.0 - (c.border_distance_m / (approach_km * 1000.0))
            s += int(round(20 + 20 * frac))
            reasons.append(f"within {approach_km:.0f} km of the border")

    if c.closing:
        s += 12
        reasons.append("track is inbound toward Lebanese airspace")

    if c.classification == "MILITARY":
        s += 25 if c.classification_confidence == "high" else 15
    elif c.classification == "STATE":
        s += 8
    elif c.classification == "UAV":
        s += 18

    if c.emergency and c.emergency != "none":
        s += 20
        reasons.append(f"emergency squawk: {EMERGENCY_MEANING.get(c.emergency, c.emergency)}")
    if c.squawk in SQUAWK_MEANING:
        s += 15
        reasons.append(f"squawk {c.squawk}: {SQUAWK_MEANING[c.squawk]}")

    if c.alt_ft is not None and c.alt_ft < 3000 and not c.on_ground:
        s += 8
        reasons.append("very low altitude")

    if c.vertical_rate_fpm is not None and c.vertical_rate_fpm < -4000:
        s += 6
        reasons.append("rapid descent")

    if c.gs_kt is not None and c.gs_kt > 480:
        s += 4

    c.risk_score = max(0, min(100, s))
    if c.risk_score >= 75:
        c.risk_level = "CRITICAL"
    elif c.risk_score >= 50:
        c.risk_level = "ALERT"
    elif c.risk_score >= 25:
        c.risk_level = "WATCH"
    else:
        c.risk_level = "NORMAL"


# How far ahead the track is projected looking for a border crossing.
PROJECTION_MAX_KM = 150.0
PROJECTION_STEP_KM = 2.0


def project_entry(c: Contact, ring: list[tuple[float, float]],
                  geo_mod) -> None:
    """Walk the current ground track forward and record where it first enters
    Lebanese territory, plus the time to get there at current groundspeed.

    This is dead-reckoning on a straight track: it ignores turns, holds and
    altitude changes, so it is a projection, not a prediction. Contacts that
    are already inside, on the ground, or without a track/speed get nothing.
    """
    if c.inside or c.on_ground or c.track_deg is None:
        return
    if c.gs_kt is None or c.gs_kt < 40.0:
        return

    km = PROJECTION_STEP_KM
    while km <= PROJECTION_MAX_KM:
        lat, lon = geo_mod.destination(c.lat, c.lon, c.track_deg, km * 1000.0)
        if geo_mod.point_in_polygon(lon, lat, ring):
            c.entry_lat = lat
            c.entry_lon = lon
            c.entry_km = km
            speed_kmh = c.gs_kt * 1.852
            c.eta_min = (km / speed_kmh) * 60.0
            return
        km += PROJECTION_STEP_KM
