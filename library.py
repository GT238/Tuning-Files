"""library.py -- the published segment library: what a tool (PcmTuner's wizard) reads to assemble a BIN from segments.

    python build_catalog.py              # writes catalog/index.json first
    python library.py                    # catalog/library/index.json and catalog/library/os/<os id>.json (manifests only)
    python library.py --with-bytes       # also catalog/library/segments/<sha256>.bin for every stock segment in the manifests
    python library.py --os 12587603      # one OS only

Derived entirely from catalog/index.json (and, with --with-bytes, the BINs under files/), so it is rebuilt, never edited. The format is
spec/SEGMENTS.md section 10. Nothing here is published yet and nothing in CI runs it.

No VIN, path, author or other identity data goes into a manifest: a BIN is described only by the ids of the segments it was made of.
"""
import argparse
import hashlib
import json
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import segdb      # noqa: E402  (its rating and coverage rules are the ones the report prints; one definition)
import segments   # noqa: E402

INDEX = ROOT / "catalog" / "index.json"
OUT = ROOT / "catalog" / "library"
FILES = ROOT / "files"
FORMAT = "tuning-files-segment-library"
FORMAT_VERSION = 1
KINDS = segdb.KINDS
CHOICE_KINDS = segdb.CHOICE_KINDS
# Offered only when the OS has been read often enough to trust the list; the wizard decides what to do with the others.
OFFER_RATINGS = ("well seeded", "partly seeded")


def gaps(spans, size):
    """The byte ranges (inclusive) of an image that no segment covers: these come from the car's own read."""
    covered = sorted((a, b) for r in spans for a, b in r)
    out, at = [], 0
    for a, b in covered:
        if a > at:
            out.append([at, a - 1])
        at = max(at, b + 1)
    if at < size:
        out.append([at, size - 1])
    return out


def seg_path(seg_id):
    return f"segments/{seg_id}.bin"


def option(seg, reads, available):
    """One selectable segment. `reads` is how many stock BINs of this OS contained these exact bytes."""
    o = {
        "id": seg["id"],
        "part_number": seg["part_number_decimal"],
        "part_number_hex": seg["part_number"],
        "cvn": seg["cvn"],
        "gm_record": seg["gm_record"],
        "length": seg["length"],
        "reads": reads,
        "file": seg_path(seg["id"]),
        "available": seg["id"] in available,
    }
    for k in ("engine", "transmission"):
        if seg.get(k):
            o["label"] = seg[k]
    return o


def manifest(db, index, os_id, available, generated):
    reads, cov = segdb.coverage(db, os_id)
    rate = segdb.rating(reads, cov)
    by_id = {s["id"]: s for s in index["segments"]}

    # placement: one layout per kind for an OS (the build warns if a BIN disagrees), taken from any sighting under this OS
    layout, size, families = {}, None, set()
    for s in index["segments"]:
        for x in s["seen_in"]:
            if x["os_id"] == os_id:
                layout[s["kind"]] = x["ranges"]
                size = x["image_size"]
                if s.get("family"):
                    families.add(s["family"])
    if not layout:
        return None

    # which stock BINs made up this OS's reads, as segment ids only
    rows = db.execute("SELECT bin_path, kind, segment_id FROM bin_segments WHERE os_id=? AND type='stock' AND modified=0", (os_id,)).fetchall()
    per_bin = defaultdict(dict)
    for path, kind, sid in rows:
        per_bin[path][kind] = sid
    compositions = Counter(json.dumps(v, sort_keys=True) for v in per_bin.values())
    count = Counter()                                   # reads per segment id
    for comp in per_bin.values():
        for sid in comp.values():
            count[sid] += 1

    kinds = {}
    for kind in KINDS:
        ids = sorted({sid for comp in per_bin.values() for k, sid in comp.items() if k == kind},
                     key=lambda i: (by_id[i]["part_number_decimal"], i))
        if not ids:
            continue
        kinds[kind] = {
            "choice": kind in CHOICE_KINDS,
            "ranges": layout[kind],
            "options": [option(by_id[i], count[i], available) for i in ids],
        }

    donors = db.execute("SELECT COUNT(DISTINCT author) FROM bins WHERE os_id=? AND type='stock'", (os_id,)).fetchone()[0]
    return {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "generated": generated,
        "os_id": os_id,
        "families": sorted(families),
        "image_size": size,
        "rating": rate,
        "offered": rate in OFFER_RATINGS,
        "stock_reads": len(reads),
        "donors": donors,
        "coverage": {k: round(cov[k]["coverage"], 2) for k in CHOICE_KINDS},
        "outside_segments": gaps([v["ranges"] for v in kinds.values()], size),
        "kinds": kinds,
        "stock_compositions": [{"reads": n, "segments": json.loads(c)} for c, n in compositions.most_common()],
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--with-bytes", action="store_true", help="write each listed stock segment's bytes as segments/<sha256>.bin")
    ap.add_argument("--os", help="one OS id only")
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args()
    if not INDEX.exists():
        sys.exit("catalog/index.json not found: run python build_catalog.py first")
    index = json.loads(INDEX.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        db = segdb.build(index, False, Path(tmp) / "s.sqlite")
        oses = [r[0] for r in db.execute("SELECT DISTINCT os_id FROM bins WHERE os_id IS NOT NULL ORDER BY os_id")]
        if a.os:
            oses = [o for o in oses if o == a.os]
        a.out.mkdir(parents=True, exist_ok=True)
        (a.out / "os").mkdir(exist_ok=True)
        available = set()
        if a.with_bytes:
            (a.out / "segments").mkdir(exist_ok=True)
        made = []
        for os_id in oses:
            m = manifest(db, index, os_id, available, index["generated"])
            if not m:
                continue
            if a.with_bytes:
                wanted = {o["id"] for v in m["kinds"].values() for o in v["options"]}
                bad = 0
                for s in index["segments"]:
                    if s["id"] not in wanted or s["id"] in available:
                        continue
                    for x in s["seen_in"]:
                        p = FILES / x["path"]
                        if not p.exists():
                            continue
                        data = p.read_bytes()
                        if not segments.is_p01_p59(data):
                            continue
                        raw = segments.body(data, segments.ranges(data)[s["kind"]])
                        if hashlib.sha256(raw).hexdigest() == s["id"]:
                            (a.out / "segments" / f"{s['id']}.bin").write_bytes(raw)
                            available.add(s["id"])
                            break
                        bad += 1
                if bad:
                    print(f"{bad} byte ranges did not hash to their id", file=sys.stderr)
                m = manifest(db, index, os_id, available, index["generated"])
            (a.out / "os" / f"{os_id}.json").write_text(json.dumps(m, indent=1) + "\n", encoding="utf-8", newline="\n")
            made.append(m)
        listing = {
            "format": FORMAT, "format_version": FORMAT_VERSION, "generated": index["generated"],
            "os": [{"os_id": m["os_id"], "families": m["families"], "rating": m["rating"], "offered": m["offered"],
                    "stock_reads": m["stock_reads"], "manifest": f"os/{m['os_id']}.json"} for m in made],
        }
        (a.out / "index.json").write_text(json.dumps(listing, indent=1) + "\n", encoding="utf-8", newline="\n")
        db.close()
    print(f"{len(made)} OS manifests in {a.out}" + (f", {len(available)} segment files" if a.with_bytes else ""), file=sys.stderr)


if __name__ == "__main__":
    main()
