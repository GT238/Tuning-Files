#!/usr/bin/env python3
"""Tests for vin.py: python spec/vin_checks.py   (run by .github/workflows/check-vectors.yml)

Uses made-up VINs with computed check digits, so no real vehicle's VIN is in the repository.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import segments  # noqa: E402
import vin  # noqa: E402

RULES = vin.load_rules()
failures = []


def check(name, got, want):
    if got != want:
        failures.append(f"{name}: got {got!r}, wanted {want!r}")


def make_vin(wmi, engine, year, serial="123456"):
    """A VIN with the right check digit: WMI (3), 4 descriptor characters, the engine (8th), the check digit (9th), the year (10th), plant, serial."""
    body = list(wmi + "ABCD" + engine + "0" + year + "F" + serial)   # index 8 (position 9) is the check digit placeholder
    for k in "0123456789X":
        body[8] = k
        if segments.vin_check_digit_ok("".join(body)):
            return "".join(body)
    raise AssertionError("no check digit fits")


def image(vin_text):
    """A 1 MB image with `vin_text` in the first VIN slot (None: blank identity block), standing in for a P01/P59 BIN."""
    d = bytearray(b"\xff" * 0x100000)
    if vin_text:
        d[segments.VIN_SLOTS[0]:segments.VIN_SLOTS[0] + 17] = vin_text.encode()
    return bytes(d)


# the segment-table test needs a real layout; these tests are about the VIN, so the layout test is stubbed
segments.is_p01_p59 = lambda data: True

# model year: one candidate inside the window, or None
w = RULES["year_window"]
for ch, want in [("V", 1997), ("W", 1998), ("X", 1999), ("Y", 2000), ("1", 2001), ("3", 2003), ("4", 2004), ("5", 2005),
                 ("9", 2009), ("A", 2010), ("B", 2011), ("C", 2012), ("D", None), ("Z", None), ("0", None), ("U", None)]:
    check(f"model_year {ch}", vin.model_year(ch, w), want)

# decode: the engine code means different things on a car and on a truck
check("truck T", vin.decode(make_vin("1GC", "T", "4"), RULES),
      {"division": "Chevrolet", "class": "truck", "year": 2004, "engine": "5.3L"})
check("truck G is 8.1", vin.decode(make_vin("1GT", "G", "4"), RULES)["engine"], "8.1L")
check("car G is 5.7", vin.decode(make_vin("1G1", "G", "4"), RULES)["engine"], "5.7L")
check("unknown WMI", vin.decode(make_vin("1G9", "T", "4"), RULES),
      {"division": None, "class": None, "year": 2004, "engine": None})
check("unknown engine code", vin.decode(make_vin("1GC", "W", "4"), RULES)["engine"], None)

# labels
check("Express is Chevrolet", vin.label_divisions("Express van", RULES), {"Chevrolet"})
check("Savana is GMC", vin.label_divisions("GMC Savana 2500 4x2 (MPV)", RULES), {"GMC"})
check("both named", vin.label_divisions("Chevrolet Express / GMC Savana", RULES), {"Chevrolet", "GMC"})
check("GTO is Pontiac", vin.label_divisions("2004 GTO", RULES), {"Pontiac"})
check("no division named", vin.label_divisions("one-ton 4x4 truck", RULES), set())
check("empty label", vin.label_divisions(None, RULES), set())
check("years single", vin.label_years("2004"), {2004})
check("years range", vin.label_years("2004-2006"), {2004, 2005, 2006})
check("years short range", vin.label_years("2004-05"), {2004, 2005})
check("years list", vin.label_years("2004, 2005"), {2004, 2005})
check("years none", vin.label_years(None), set())

good = make_vin("1GC", "T", "4")
cal53 = {"engine": "5.3L", "transmission": "4L60E"}
cal60 = {"engine": "6.0L", "transmission": "4L60E"}


def run(vin_text, entry, coded=None):
    return vin.check(image(vin_text), entry, RULES, coded)


r = run(good, {"vehicle": "2004 Chevrolet Silverado 1500", "years": "2004"}, cal53)
check("all agree", r["status"], "match")
check("facts", r["says"], {"division": "Chevrolet", "year": 2004, "engine": "5.3L"})

r = run(good, {"vehicle": "GMC Sierra", "years": "2004"}, cal53)
check("wrong make", (r["status"], [p["field"] for p in r["problems"]]), ("mismatch", ["vehicle"]))

r = run(good, {"vehicle": "Chevrolet Silverado", "years": "2003"}, cal53)
check("wrong year", (r["status"], [p["field"] for p in r["problems"]]), ("mismatch", ["years"]))

r = run(good, {"vehicle": "Chevrolet Silverado", "years": "2003-2004"}, cal53)
check("year inside a range", r["status"], "match")

r = run(good, {"vehicle": "Chevrolet Silverado"}, cal60)
check("VIN engine against the calibration", (r["status"], [(p["field"], p["calibration"]) for p in r["problems"]]),
      ("mismatch", [("engine", True)]))

r = run(good, {"vehicle": "Chevrolet Silverado", "engine": "6.0L LQ4"}, None)
check("VIN engine against a typed label", (r["status"], [(p["field"], p["calibration"]) for p in r["problems"]]),
      ("mismatch", [("engine", False)]))

r = run(good, {"vehicle": "Chevrolet Silverado", "years": "2003", "years_from": "vin"}, cal53)
check("a year read from the VIN is not compared with itself", r["status"], "match")

r = run(good, {"vehicle": "one-ton truck"}, None)
check("nothing to compare", r["status"], "decoded")

check("blank identity block", run(None, {"vehicle": "x"})["status"], "none")
bad = good[:8] + ("0" if good[8] != "0" else "1") + good[9:]
check("bad check digit", run(bad, {"vehicle": "Chevrolet"})["status"], "none")

# the VIN itself must never come out of a check
out = json.dumps(run(good, {"vehicle": "GMC", "years": "1999", "engine": "8.1L"}, cal60))
check("the VIN is not in the result", good in out or good[9:] in out, False)

# only the masked form comes out: serial (characters 12-17) hidden, everything that says what the vehicle is kept
m = run(good, {"vehicle": "GMC"}, None)["masked"]
check("masked VIN keeps the first 11 characters", m, good[:11] + "******")
check("masked VIN hides the serial", good[11:] in m, False)
check("no VIN, no masked form", run(None, {"vehicle": "x"})["masked"], None)

# a file name never carries a full VIN
check("VIN removed from a file name", vin.scrub_name(f"2004 GTO 5.7 - 12587604 - {good}.bin"), "2004 GTO 5.7 - 12587604.bin")
check("a name that is only a VIN", vin.scrub_name(f"{good}.bin"), "read.bin")
check("a name without a VIN is untouched", vin.scrub_name("04_hummer_lq4.bin"), "04_hummer_lq4.bin")
check("an OS id is not mistaken for a VIN", vin.scrub_name("OS-12587603-Release.xdf"), "OS-12587603-Release.xdf")

# the rules file is well formed: every WMI has a division and a class, every engine class has a WMI using it
classes = {v["class"] for v in RULES["wmi"].values()}
for cls in [k for k in RULES["engine_codes"] if not k.startswith("_")]:
    check(f"engine class {cls} is used by a WMI", cls in classes, True)
for wmi, v in RULES["wmi"].items():
    check(f"{wmi} division is a known brand", v["division"] in RULES["brands"], True)

if failures:
    print("vin checks FAILED:")
    for f in failures:
        print("  " + f)
    sys.exit(1)
print("vin checks: all behave")
