"""vin.py -- what a BIN's own VIN says about the vehicle, checked against the catalogue entry. See spec/vin_rules.json.

Reads the VIN out of a P01/P59 image (the two slots of the identity block, spec/SEGMENTS.md), decodes the make, model year and
engine, and compares them with the entry's vehicle, years and (via the calibration) engine. The full VIN is never returned: only the
three decoded facts, the result, and the VIN with its serial number masked (mask), so nothing the catalogue publishes can identify
a donor vehicle. The BIN itself is never altered: the full VIN stays in the file.
Used by build_catalog.py and by .github/scripts/take-submission.py. No third-party dependencies.
"""
import json
import re
from pathlib import Path

import segments

RULES_PATH = Path(__file__).resolve().parent / "spec" / "vin_rules.json"
_YEAR_LETTERS = "ABCDEFGHJKLMNPRSTVWXY"      # 1980 (A) .. 2000 (Y); the cycle repeats from 2010
_YEAR_RE = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")


def load_rules(path=None):
    return json.loads(Path(path or RULES_PATH).read_text(encoding="utf-8"))


def read_vin(data):
    """The check-digit-valid VIN a P01/P59 image carries, or None. A BIN of any other layout has no known VIN slots."""
    if not segments.is_p01_p59(data):
        return None
    for at in segments.VIN_SLOTS:
        raw = data[at:at + 17]
        if segments._VIN.fullmatch(raw) and len(set(raw)) > 1:
            vin = raw.decode("ascii")
            if segments.vin_check_digit_ok(vin):
                return vin
    return None


def mask(vin):
    """The VIN with its serial number (characters 12-17) hidden: make, series, engine, check digit, model year and plant stay, which
    is everything that says what the vehicle is. The serial only says which one it was. This is the only form the catalogue publishes."""
    return vin[:11] + "*" * 6


def scrub_name(name):
    """A file name with any full VIN removed (and the separator it hung on), so a name never publishes a serial number."""
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    out = re.sub(r"[\s_.-]*(?<![A-Za-z0-9])(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-HJ-NPR-Z0-9]{17}(?![A-Za-z0-9])", "", stem).strip(" ._-")
    if out == stem:
        return name
    return (out or "read") + (dot + ext if dot else "")


def model_year(char, window):
    """The model year the VIN's 10th character stands for, inside the window of years these calibrations exist in; None if there is
    not exactly one."""
    if char in _YEAR_LETTERS:
        cands = [1980 + _YEAR_LETTERS.index(char), 2010 + _YEAR_LETTERS.index(char)]
    elif char in "123456789":
        cands = [1980 + int(char), 2000 + int(char)]
    else:
        return None
    inside = [y for y in cands if window[0] <= y <= window[1]]
    return inside[0] if len(inside) == 1 else None


def decode(vin, rules):
    """{division, class, year, engine}: each is None when the VIN does not say or no rule covers it."""
    w = rules["wmi"].get(vin[:3])
    cls = w["class"] if w else None
    return {
        "division": w["division"] if w else None,
        "class": cls,
        "year": model_year(vin[9], rules["year_window"]),
        "engine": rules["engine_codes"].get(cls, {}).get(vin[7]) if cls else None,
    }


def label_divisions(vehicle, rules):
    """The divisions a vehicle label names, by the model and brand words it contains."""
    text = f" {re.sub(r'[^a-z0-9]+', ' ', (vehicle or '').lower())} "
    return {div for div, words in rules["brands"].items() if not div.startswith("_")
            for w in words if f" {w} " in text}


def label_years(years):
    """The model years an entry's `years` text states: '2004', '2004-2005', '2004, 2005'."""
    text = str(years or "")
    found = {int(y) for y in _YEAR_RE.findall(text)}
    m = re.search(r"((?:19|20)\d{2})\s*[-\u2013]\s*((?:19|20)?\d{2,4})", text)
    if m:
        a = int(m.group(1)); b = m.group(2)
        b = int(b) if len(b) == 4 else int(str(a)[:2] + b)
        if a <= b <= a + 30:
            found |= set(range(a, b + 1))
    return found


def check(data, entry, rules, coded=None):
    """Compare what the BIN's VIN says with the entry.

    Returns {status, says, problems}:
      status   'none'      no valid VIN to read (another layout, a blank identity block, a VIN with a bad check digit)
               'decoded'   the VIN was read, but nothing in the entry could be compared with it
               'match'     everything that could be compared agrees
               'mismatch'  something disagrees; each is listed in `problems`
      says     {division, year, engine}: the decoded facts
      masked   the VIN with its serial hidden, e.g. 6G2VX12G84L******
      problems [{field, entry, vin_says, calibration}]; `calibration` is True when the VIN's engine contradicts the engine code inside
               the calibration itself. That is not a mislabelled file name: the PCM was probably reflashed or moved from another
               vehicle, and it keeps the old VIN. It is flagged for a person, never an error.
    `coded` is {engine, transmission} as the calibration states them (segments.coded_fields), if known.
    """
    vin = read_vin(data)
    if vin is None:
        return {"status": "none", "says": {}, "problems": [], "masked": None}
    d = decode(vin, rules)
    says = {k: d[k] for k in ("division", "year", "engine") if d[k]}
    problems, compared = [], 0

    if d["year"] and entry.get("years") and entry.get("years_from") != "vin":
        claimed = label_years(entry["years"])
        if claimed:
            compared += 1
            if d["year"] not in claimed:
                problems.append({"field": "years", "entry": str(entry["years"]), "vin_says": str(d["year"]), "calibration": False})

    if d["division"]:
        named = label_divisions(entry.get("vehicle"), rules)
        if named:
            compared += 1
            if d["division"] not in named:
                problems.append({"field": "vehicle", "entry": str(entry.get("vehicle")), "vin_says": d["division"], "calibration": False})

    if d["engine"]:
        cal = (coded or {}).get("engine")
        if cal:
            compared += 1
            if not segments.labels_agree(d["engine"], cal):
                problems.append({"field": "engine", "entry": f"calibration: {cal}", "vin_says": d["engine"], "calibration": True})
        elif entry.get("engine") and entry.get("engine_from") != "calibration":
            compared += 1
            if not segments.labels_agree(d["engine"], entry["engine"]):
                problems.append({"field": "engine", "entry": str(entry["engine"]), "vin_says": d["engine"], "calibration": False})

    status = "mismatch" if problems else ("match" if compared else "decoded")
    return {"status": status, "says": says, "problems": problems, "masked": mask(vin)}
