#!/usr/bin/env python3
"""Checks that the CVN evidence grades behave as data/README.md says, using a stock BIN from files/ and temporary reference files.

  reference row   -> match (and a different CVN -> modified)
  candidate row   -> candidate; a different CVN or no row -> unknown, never modified
  candidate row for a part number that also has a reference row -> ignored for the verdict, flagged by --validate
"""
import csv
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import cvn  # noqa: E402


def write(rows):
    f = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, newline="", encoding="utf-8")
    w = csv.writer(f)
    w.writerow(["part_number", "cvn", "source"])
    w.writerows(rows)
    f.close()
    return Path(f.name)


def main():
    bin_path = next((p for p in sorted((ROOT / "files").rglob("*.bin")) if cvn.p01_p59_segments(p.read_bytes())), None)
    if bin_path is None:
        print("cvn grades: skipped (no P01/P59 BIN in files/)")
        return 0
    data = bin_path.read_bytes()
    segs = cvn.p01_p59_segments(data)
    name, pn, value = segs[1]
    pn = str(pn)
    wrong = "0001" if value != "0001" else "0002"
    failures = []

    def verdict(rows):
        path = write(rows)
        v = cvn.check(data, cvn.load_reference(path), cvn.load_candidates(path))
        return next(s["result"] for s in v["segments"] if s["name"] == name), v["status"]

    def expect(label, got, want):
        if got != want:
            failures.append(f"{label}: got {got}, want {want}")

    expect("reference row, same CVN", verdict([(pn, value, "snapshot-x")])[0], "match")
    expect("reference row, other CVN", verdict([(pn, wrong, "snapshot-x")])[0], "modified")
    expect("read row, same CVN", verdict([(pn, value, "read-someone-2026-12-01")])[0], "match")
    expect("candidate row, same CVN", verdict([(pn, value, "candidate-3-independent-bins")])[0], "candidate")
    expect("candidate row, other CVN: never 'modified'", verdict([(pn, wrong, "candidate-3-independent-bins")])[0], "unknown")
    expect("no row", verdict([])[0], "unknown")
    expect("candidate loses to a reference row", verdict([(pn, wrong, "snapshot-x"), (pn, value, "candidate-3-bins")])[0], "modified")

    path = write([(pn, value, "snapshot-x"), (pn, value, "candidate-3-bins")])
    if not any("candidate and also a reference" in m for m in cvn.validate_reference(path)):
        failures.append("validate: a redundant candidate row was not flagged")
    if not cvn.validate_reference(write([(pn, value, "somebody said so")])):
        failures.append("validate: an unknown source was accepted")
    if cvn.validate_reference():
        failures.append("validate: the real reference file has problems")

    for m in failures:
        print("FAIL: " + m)
    print("cvn grades: " + ("all behave" if not failures else f"{len(failures)} failed"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
