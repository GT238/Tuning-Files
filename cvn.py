#!/usr/bin/env python3
"""
cvn.py -- check GM calibration segments against their factory CVNs.

A GM PCM image is made of segments: the operating system, and calibration segments (engine, engine diagnostics, transmission,
transmission diagnostics, fuel, system, speedometer). Each segment carries its own GM part number in its header, and GM assigns
each part number a CVN (Calibration Verification Number). For P01/P59 PCMs the CVN is the CRC-16 of the segment.

So for each segment of a BIN this works out the CVN and looks the part number up in data/gm-cvn-reference.csv:
    match      the segment is byte for byte what GM released under that part number
    modified   the segment has been changed (a tune, a corrupted file, or a "stock" file that is not stock)
    unknown    the part number is not in the reference list, so nothing can be said
    candidate  the part number is not in GM's list, but the segment's CVN is one the archive has seen in files believed to be
               stock (data/README.md, "Evidence grades"). Weaker than a match; it never fails a file and never vouches for one.

What this does NOT tell you: a file whose segments all match may still have had whole segments swapped in from another
calibration (a different transmission or fuel segment). Each swapped segment is genuine, so it matches; only a list of which
segments GM shipped together could catch that.

One quirk of the reference: for some older P01 part numbers (1999-2000 calibrations) it holds the CVN with its two bytes the
other way round. A segment whose CVN matches only that way is counted as a match and marked as such.

Supported layouts: P01 (512 KB) and P59 (1 MB). Other PCM families are reported as not supported.

This code was written for the archive. The P01/P59 segment layout and the CVN method (CRC-16/ARC per segment) follow what
Universal Patcher (github.com/joukoy/UniversalPatcher) describes in its P01-P59.xml; the reference CVNs and their license are
described in data/README.md.

Usage:
    python cvn.py FILE.bin [...]           print each segment and the verdict
    python cvn.py --validate                check data/gm-cvn-reference.csv (columns, hex, known sources, no redundant candidates)
    python cvn.py --check BASE [REFERENCE]  (CI) check the BINs a pull request adds or changes since commit BASE;
                                            fails if a BIN filed under stock/ has a modified segment
"""

import csv
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REFERENCE = ROOT / "data" / "gm-cvn-reference.csv"

# Evidence grades of a reference row, by the start of its `source`:
#   snapshot-*   GM's own list (as shipped with Universal Patcher)              -> reference
#   read-*       a CVN read from a PCM that was never reprogrammed (OBD Mode 9)  -> reference
#   candidate-*  the same CVN calculated from several independent BINs believed to be stock, not confirmed by GM or a car
# Reference rows can fail a file filed as stock. Candidate rows never can.
REFERENCE_SOURCES = ("snapshot-", "read-")
CANDIDATE_SOURCES = ("candidate-",)

SEGMENT_NAMES = ["Engine cal", "Engine diag", "Trans cal", "Trans diag", "Fuel", "System", "Speedo"]


def _crc16_table():
    # CRC-16/ARC: polynomial 0x8005 reflected (0xA001), initial value 0, as GM uses for the P01/P59 CVN.
    table = []
    for i in range(256):
        v = i
        for _ in range(8):
            v = (v >> 1) ^ 0xA001 if v & 1 else v >> 1
        table.append(v)
    return table


_TABLE = _crc16_table()


def crc16(data):
    c = 0
    for b in data:
        c = (c >> 8) ^ _TABLE[(c ^ b) & 0xFF]
    return c


def _u32(b, a):
    return int.from_bytes(b[a:a + 4], "big")


def _cvn(data):
    c = crc16(data)
    return f"{((c & 0xFF) << 8) | (c >> 8):04X}"  # GM writes the CRC high byte first


def p01_p59_segments(data):
    """The segments of a P01/P59 image as (name, part number, CVN), or None if the image is not laid out like one.

    The image starts with a table: 0x504 OS part number, 0x510 end of the OS, then a start/end address pair (8 bytes) per
    calibration segment from 0x514. Each calibration segment has its part number 4 bytes in. The OS CVN covers 0-0x3FFF plus
    0x20000 up to the end of the OS.
    """
    if len(data) not in (0x80000, 0x100000):
        return None
    os_end = _u32(data, 0x510)
    if not 0x20000 < os_end < len(data):
        return None
    segs = [("OS", _u32(data, 0x504), _cvn(data[0:0x4000] + data[0x20000:os_end + 1]))]
    for i, name in enumerate(SEGMENT_NAMES):
        p = 0x514 + 8 * i
        start, end = _u32(data, p), _u32(data, p + 4)
        if not 0 < start < end < len(data):
            return None
        segs.append((name, _u32(data, start + 4), _cvn(data[start:end + 1])))
    if not all(1_000_000 <= pn <= 99_999_999 for _, pn, _ in segs):
        return None  # not plausible GM part numbers: some other layout that happens to fit
    return segs


def _rows(path):
    if path.exists():
        with open(path, encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                yield (row["part_number"].strip(), row["cvn"].strip().upper().lstrip("0").rjust(4, "0"),
                       (row.get("source") or "").strip())


def load_reference(path=REFERENCE):
    """part number -> set of CVNs that GM (or a car read) vouches for. Candidate rows are not included."""
    ref = {}
    for pn, cvn, source in _rows(path):
        if not source.startswith(CANDIDATE_SOURCES):
            ref.setdefault(pn, set()).add(cvn)
    return ref


def load_candidates(path=REFERENCE):
    """part number -> set of candidate CVNs: seen in independent files believed stock, but not confirmed."""
    cand = {}
    for pn, cvn, source in _rows(path):
        if source.startswith(CANDIDATE_SOURCES):
            cand.setdefault(pn, set()).add(cvn)
    return cand


def validate_reference(path=REFERENCE):
    """Problems in the reference file, as a list of messages (empty = fine)."""
    problems, seen = [], {}
    known = REFERENCE_SOURCES + CANDIDATE_SOURCES
    for n, (pn, cvn, source) in enumerate(_rows(path), start=2):
        if not pn.isdigit():
            problems.append(f"line {n}: part number {pn!r} is not a number")
        if not all(c in "0123456789ABCDEF" for c in cvn) or not 4 <= len(cvn) <= 8:
            problems.append(f"line {n}: CVN {cvn!r} is not 4 to 8 hex digits")
        if not source.startswith(known):
            problems.append(f"line {n}: source {source!r} must start with one of {', '.join(known)}")
        seen.setdefault(pn, {}).setdefault(cvn, set()).add(source.split("-")[0])
    for pn, by_cvn in seen.items():
        for cvn, kinds in by_cvn.items():
            if "candidate" in kinds and len(kinds) > 1:
                problems.append(f"part {pn}: CVN {cvn} is a candidate and also a reference row; drop the candidate row")
    return problems


def check(data, ref, candidates=None):
    """Verdict for one image: None if the layout is not supported, else a dict with
    status:   "match"     every segment found in the reference matches (and at least one was found)
              "modified"  at least one segment differs from its reference CVN
              "candidate" nothing is in GM's list, but at least one segment matches a candidate CVN
              "unknown"   no segment's part number is in the reference
    segments: [{name, pn, cvn, result: match|modified|unknown, expected}]
    """
    segs = p01_p59_segments(data)
    if segs is None:
        return None
    candidates = candidates or {}
    out = []
    for name, pn, cvn in segs:
        expected = ref.get(str(pn))
        # For some older P01 part numbers (1999-2000 calibrations, such as 9358673) the reference holds the CVN with its two
        # bytes the other way round, so a stock file misses on every segment by exactly a byte swap. Count that as a match and
        # say so ("swapped"); the chance of a changed segment matching that way by accident is 1 in 65,536.
        swapped = bool(expected) and cvn not in expected and (cvn[2:] + cvn[:2]).lstrip("0").rjust(4, "0") in expected
        if expected:
            result = "match" if cvn in expected or swapped else "modified"
        else:
            # Not in GM's list. A candidate CVN can only ever say "seen before in believed-stock files", never "modified".
            result = "candidate" if cvn in candidates.get(str(pn), ()) else "unknown"
        out.append({"name": name, "pn": str(pn), "cvn": cvn, "result": result,
                    **({"swapped": True} if swapped else {}),
                    **({"expected": sorted(expected)} if expected and (result == "modified" or swapped) else {})})
    results = {s["result"] for s in out}
    status = ("modified" if "modified" in results else "match" if "match" in results
              else "candidate" if "candidate" in results else "unknown")
    return {"status": status, "segments": out}


def describe(v):
    if v is None:
        return "CVN: this PCM type is not supported yet"
    lines = [f"CVN: {v['status']}"]
    for s in v["segments"]:
        if s.get("swapped"):
            extra = f" (GM's list has the bytes the other way round: {', '.join(s['expected'])})"
        else:
            extra = f" (GM: {', '.join(s['expected'])})" if s.get("expected") else ""
        lines.append(f"  {s['name']:<12} part {s['pn']:<9} CVN {s['cvn']}  {s['result']}{extra}")
    return "\n".join(lines)


def ci_check(base, reference=None):
    """Check the BINs changed since BASE. A BIN under stock/ with a modified segment fails; tunes are only reported.

    The workflow passes the reference list as it was at BASE, so a pull request cannot vouch for its own file by adding
    a CVN to the list.
    """
    out = subprocess.run(["git", "diff", "-z", "--name-only", "--diff-filter=AMR", f"{base}...HEAD", "--", "files"],
                         capture_output=True, check=True).stdout.decode("utf-8")
    ref = load_reference(Path(reference) if reference else REFERENCE)
    cand = load_candidates(Path(reference) if reference else REFERENCE)
    rows, failed = [], 0
    for path in filter(None, out.split("\0")):
        if not path.lower().endswith(".bin") or not Path(path).exists():
            continue
        v = check(Path(path).read_bytes(), ref, cand)
        is_stock = "/stock/" in path
        if v is None:
            verdict = "not supported (not a P01/P59 image)"
        elif v["status"] == "modified" and is_stock:
            verdict = "**FAIL**: filed as stock, but " + ", ".join(s["name"] for s in v["segments"] if s["result"] == "modified") \
                      + " differ from GM's CVN. Submit it as a tune, or not at all."
            failed += 1
        elif v["status"] == "modified":
            verdict = "modified segments (expected for a tune): " + ", ".join(s["name"] for s in v["segments"] if s["result"] == "modified")
        elif v["status"] == "match":
            unknown = [s["name"] for s in v["segments"] if s["result"] in ("unknown", "candidate")]
            swapped = [s["name"] for s in v["segments"] if s.get("swapped")]
            verdict = "matches GM's CVNs" + (f" (no record for: {', '.join(unknown)})" if unknown else "") \
                      + (f" (GM's list has the bytes the other way round for: {', '.join(swapped)})" if swapped else "")
        elif v["status"] == "candidate":
            verdict = "no GM record; matches CVNs seen in other believed-stock files (candidate, not confirmed)"
        else:
            verdict = "no GM record for these part numbers"
        print(f"[{verdict.split(':')[0].strip('*')}] {path}")
        rows.append(f"| `{path}` | {verdict} |")
    summary = ["## CVN check (factory calibration records)", ""]
    if rows:
        summary += ["A matching CVN means the segment is exactly what GM released. A file filed under `stock/` must not have modified segments.",
                    "", "| file | result |", "|---|---|", *rows]
    else:
        summary.append("No BIN files were added or changed.")
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as f:
            f.write("\n".join(summary) + "\n\n")
    return 1 if failed else 0


def main(argv):
    if argv[:1] == ["--validate"]:
        problems = validate_reference()
        for m in problems:
            print("ERROR: " + m)
        print("reference file: " + ("OK" if not problems else f"{len(problems)} problem(s)"))
        return 1 if problems else 0
    if len(argv) >= 2 and argv[0] == "--check":
        return ci_check(argv[1], argv[2] if len(argv) > 2 else None)
    if not argv:
        print(__doc__)
        return 2
    ref, cand = load_reference(), load_candidates()
    for p in argv:
        print(p)
        print(describe(check(Path(p).read_bytes(), ref, cand)))
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
