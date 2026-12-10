"""Golden vectors for P01/P59 images (schema 2, see spec/SEGMENTS.md section 6).

    python spec/vectors.py make     # write spec/vectors/<sha256 prefix>.json for every P01/P59 BIN in files/ (review the diff!)
    python spec/vectors.py check    # recompute every vector and compare; exits 1 on any difference

A vector holds no bytes: it names a file by sha256 and lists the expected answers. `check` finds the file by sha256 under
files/ (or --search DIR, repeatable) and SKIPS, visibly, a vector whose file it does not have. The negative cases are built
in memory, so they always run.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import cvn  # noqa: E402
import segments  # noqa: E402

VECTORS = ROOT / "spec" / "vectors"


def answer(data):
    """The vector for one image, or None if it is not a P01/P59. The one place the expected values are computed."""
    parts = cvn.p01_p59_segments(data)
    if parts is None:
        return None
    verdict = cvn.check(data, cvn.load_reference())
    rs = segments.ranges(data)
    sums = {k: (s, c) for k, s, c in segments.checksums(data)}
    out = []
    for kind, (_, pn, c), v in zip(segments.ALL_KINDS, parts, verdict["segments"]):
        stored, computed = sums[kind]
        out.append({
            "name": kind, "ranges": [list(r) for r in rs[kind]],
            "part_number": f"{pn:08X}", "cvn": c,
            "stored_checksum": stored, "computed_checksum": computed, "checksum_ok": stored == computed,
            "verdict": v["result"], "verdict_swapped": bool(v.get("swapped")),
            "id": hashlib.sha256(segments.body(data, rs[kind])).hexdigest(),
        })
    return {
        "schema": 2,
        "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
        "os_id": int.from_bytes(data[0x504:0x508], "big"),
        "segment_convention": "start/end inclusive; start is the checksum word",
        "identity_block": segments.identity_class(data),
        "coded_fields": segments.coded_fields(data, segments.load_coded_rules()),
        "segments": out,
    }


def negatives():
    """(label, image) pairs that must be refused as not P01/P59."""
    good = bytes(0x80000)
    yield "all zero, 512 KiB", good
    yield "all 0xFF, 1 MiB", b"\xff" * 0x100000
    yield "wrong size", b"\x00" * 1000
    yield "wrong size, one byte short", b"\xff" * (0x100000 - 1)
    # a real-looking header with a nonsense segment table: build from the first available stock BIN
    for p in sorted((ROOT / "files").rglob("*.bin")):
        d = bytearray(p.read_bytes())
        if cvn.p01_p59_segments(bytes(d)) is not None:
            d[0x510:0x514] = b"\xff\xff\xff\xff"
            yield "valid image with an erased OS end", bytes(d)
            d2 = bytearray(p.read_bytes())
            d2[0x504:0x508] = b"\x00\x00\x00\x00"
            yield "valid image with a zero OS part number", bytes(d2)
            yield "valid image, truncated by half", bytes(d2[: len(d2) // 2])
            break


def index_by_sha(search):
    found = {}
    for base in search:
        for p in Path(base).rglob("*"):
            if p.is_file() and p.suffix.lower() == ".bin":
                found[hashlib.sha256(p.read_bytes()).hexdigest()] = p
    return found


def make():
    VECTORS.mkdir(parents=True, exist_ok=True)
    n = 0
    for p in sorted((ROOT / "files").rglob("*.bin")):
        v = answer(p.read_bytes())
        if v is None:
            continue
        v["file_hint"] = p.relative_to(ROOT / "files").as_posix()
        (VECTORS / f"{v['sha256'][:12]}.json").write_text(json.dumps(v, indent=1) + "\n", encoding="utf-8")
        n += 1
    print(f"wrote {n} vectors to {VECTORS}")
    return 0


def check(search):
    index = index_by_sha(search)
    ok = bad = skipped = 0
    for vp in sorted(VECTORS.glob("*.json")):
        want = json.loads(vp.read_text(encoding="utf-8"))
        want.pop("file_hint", None)
        path = index.get(want["sha256"])
        if path is None:
            skipped += 1
            print(f"SKIP {vp.name}: no file with that sha256 here")
            continue
        got = answer(path.read_bytes())
        if got == want:
            ok += 1
            continue
        bad += 1
        print(f"FAIL {vp.name}")
        for k in want:
            if got is None or got.get(k) != want[k]:
                print(f"   {k}: expected {want[k] if k != 'segments' else '...'}, got {None if got is None else (got.get(k) if k != 'segments' else '...')}")
        if got and got["segments"] != want["segments"]:
            for a, b in zip(want["segments"], got["segments"]):
                if a != b:
                    print(f"   segment {a['name']}: " + ", ".join(f"{k} {a[k]}!={b[k]}" for k in a if a[k] != b[k]))
    refused = 0
    for label, img in negatives():
        if answer(img) is None:
            refused += 1
        else:
            bad += 1
            print(f"FAIL negative: '{label}' was accepted as a P01/P59")
    cases = json.loads((ROOT / "spec" / "labels.json").read_text(encoding="utf-8"))["cases"]
    for c in cases:
        if segments.labels_agree(c["a"], c["b"]) != c["agree"]:
            bad += 1
            print(f"FAIL label case: {c['a']!r} vs {c['b']!r} should {'agree' if c['agree'] else 'differ'}")
    print(f"vectors: {ok} ok, {bad} failed, {skipped} skipped (file not present); negatives refused: {refused}; label cases: {len(cases)}")
    return 1 if bad else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["make", "check"])
    ap.add_argument("--search", action="append", help="folder to look for BINs in (default: files/)")
    a = ap.parse_args()
    sys.exit(make() if a.command == "make" else check(a.search or [ROOT / "files"]))
