"""library.py -- the published segment library: what a tool (PcmTuner's wizard) reads to assemble a BIN from segments.

    python build_catalog.py              # writes catalog/index.json first
    python library.py                    # catalog/library/index.json and catalog/library/os/<os id>.json (manifests only)
    python library.py --with-bytes       # also catalog/library/segments/<sha256>.bin for every stock segment in the manifests
    python library.py --os 12587603      # one OS only

Derived entirely from catalog/index.json (and, with --with-bytes, the BINs under files/), so it is rebuilt, never edited. The format is
spec/SEGMENTS.md section 10. build_catalog.py runs this on every build (into <out>/library/, with the segment files unless
--no-segment-files is given), and the site publishes it beside the catalogue's index.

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


def write_library(index, out, files_dir=FILES, only=None, with_bytes=True):
    """Writes the published library under `out`: index.json, os/<os id>.json and (with_bytes) segments/<sha256>.bin.

    Only files this module writes are replaced, so a leftover from an earlier build cannot be served as current. Returns
    (manifests, ids of the segment files written). Every segment file is checked against its id before it is written.
    """
    out = Path(out)
    (out / "os").mkdir(parents=True, exist_ok=True)
    (out / "segments").mkdir(parents=True, exist_ok=True)
    for old in list((out / "os").glob("*.json")) + list((out / "segments").glob("*.bin")) + [out / "index.json"]:
        if old.exists():
            old.unlink()
    available = set()
    made = []
    with tempfile.TemporaryDirectory() as tmp:
        db = segdb.build(index, False, Path(tmp) / "s.sqlite")
        oses = [r[0] for r in db.execute("SELECT DISTINCT os_id FROM bins WHERE os_id IS NOT NULL ORDER BY os_id")]
        if only:
            oses = [o for o in oses if o == only]
        for os_id in oses:
            m = manifest(db, index, os_id, available, index["generated"])
            if not m:
                continue
            if with_bytes:
                wanted = {o["id"] for v in m["kinds"].values() for o in v["options"]}
                for s in index["segments"]:
                    if s["id"] not in wanted or s["id"] in available:
                        continue
                    for x in s["seen_in"]:
                        p = Path(files_dir) / x["path"]
                        if not p.exists():
                            continue
                        data = p.read_bytes()
                        if not segments.is_p01_p59(data):
                            continue
                        raw = segments.body(data, segments.ranges(data)[s["kind"]])
                        if hashlib.sha256(raw).hexdigest() == s["id"]:
                            (out / "segments" / f"{s['id']}.bin").write_bytes(raw)
                            available.add(s["id"])
                            break
                m = manifest(db, index, os_id, available, index["generated"])
            (out / "os" / f"{os_id}.json").write_text(json.dumps(m, indent=1) + "\n", encoding="utf-8", newline="\n")
            made.append(m)
        db.close()
    listing = {
        "format": FORMAT, "format_version": FORMAT_VERSION, "generated": index["generated"],
        "os": [{"os_id": m["os_id"], "families": m["families"], "rating": m["rating"], "offered": m["offered"],
                "stock_reads": m["stock_reads"], "manifest": f"os/{m['os_id']}.json"} for m in made],
    }
    (out / "index.json").write_text(json.dumps(listing, indent=1) + "\n", encoding="utf-8", newline="\n")
    return made, available


def verify_library(out):
    """Re-reads what write_library wrote and returns a list of problems (empty when it is consistent).

    Every segment file present must hash to its name; a manifest option says `available` exactly when its file is there; every stock
    composition names only listed segments; the index names every manifest.
    """
    out = Path(out)
    problems = []
    try:
        listing = json.loads((out / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"index.json unreadable: {e}"]
    if listing.get("format") != FORMAT or listing.get("format_version") != FORMAT_VERSION:
        problems.append("index.json has the wrong format or version")
    for f in (out / "segments").glob("*.bin"):
        if hashlib.sha256(f.read_bytes()).hexdigest() != f.stem:
            problems.append(f"segments/{f.name} does not hash to its name")
    for entry in listing.get("os", []):
        mp = out / entry["manifest"]
        if not mp.exists():
            problems.append(f"{entry['manifest']} is listed but missing")
            continue
        m = json.loads(mp.read_text(encoding="utf-8"))
        ids = {}
        for kind, k in m["kinds"].items():
            for o in k["options"]:
                ids.setdefault(kind, set()).add(o["id"])
                there = (out / o["file"]).exists()
                if there != o["available"]:
                    problems.append(f"{entry['manifest']}: {kind} {o['part_number']} says available={o['available']} but the file is {'there' if there else 'missing'}")
        for c in m["stock_compositions"]:
            for kind, sid in c["segments"].items():
                if sid not in ids.get(kind, ()):
                    problems.append(f"{entry['manifest']}: a stock composition names a {kind} segment that is not listed")
    return problems


KIND_NAMES = {"OS": "Operating system", "EngineCal": "Engine calibration", "EngineDiag": "Engine diagnostics", "TransCal": "Transmission calibration",
              "TransDiag": "Transmission diagnostics", "Fuel": "Fuel", "System": "System", "Speedometer": "Speedometer"}
RATING_TEXT = {"well seeded": "well seeded", "partly seeded": "partly seeded", "thin": "thin (too few stock reads to offer it in the wizard yet)"}

PAGE_STYLE = """
.os { border: 1px solid var(--line); background: var(--panel); border-radius: 6px; margin: 14px 0; padding: 4px 14px 10px; }
.os h2 { margin: 10px 0 2px; font-size: 1.15rem; }
.os .meta { color: var(--muted); margin: 0 0 6px; font-size: .9rem; }
.os h3 { margin: 14px 0 4px; font-size: .95rem; color: var(--accent); }
.os table { width: 100%; border-collapse: collapse; table-layout: fixed; font-size: .88rem; }
.os th:nth-child(1) { width: 11%; } .os th:nth-child(2) { width: 8%; } .os th:nth-child(3) { width: 27%; }
.os th:nth-child(4) { width: 12%; } .os th:nth-child(5) { width: 8%; } .os th:nth-child(6) { width: 14%; } .os th:nth-child(7) { width: 20%; }
.os th, .os td { text-align: left; padding: 3px 8px; border-bottom: 1px solid var(--line); }
.os th { color: var(--muted); font-weight: 600; }
.os td.num, .os th.num { text-align: right; }
.toc a { margin-right: 14px; }
"""


def write_segments_page(library_dir, out_html):
    """Writes a static page listing the published segment library: each operating system, and under it the segments by kind.

    It reads the manifests in `library_dir` (so it always agrees with what the Tuner's wizard can fetch) and links each segment's file
    when it is published. Returns the number of segments listed.
    """
    from html import escape as h
    library_dir = Path(library_dir)
    idx = json.loads((library_dir / "index.json").read_text(encoding="utf-8"))
    manifests = [json.loads((library_dir / e["manifest"]).read_text(encoding="utf-8")) for e in idx["os"]]
    manifests.sort(key=lambda m: (not m["offered"], -m["stock_reads"], m["os_id"]))
    listed = 0
    body = []
    toc = " ".join(f'<a href="#os-{h(m["os_id"])}">{h(m["os_id"])}</a>' for m in manifests)
    for m in manifests:
        fam = ", ".join(m.get("families") or [])
        state = "offered in PcmTuner's wizard" if m["offered"] else "not offered in the wizard yet"
        body.append(f'<section class="os" id="os-{h(m["os_id"])}"><h2>Operating system {h(m["os_id"])}</h2>')
        body.append(f'<p class="meta">{h(fam)} &middot; {m["image_size"] // 1024} KiB image &middot; {m["stock_reads"]} stock read(s) &middot; '
                    f'seeding: {h(RATING_TEXT.get(m["rating"], m["rating"]))} &middot; {h(state)}</p>')
        for kind in KINDS:
            k = m["kinds"].get(kind)
            if not k:
                continue
            opts = sorted(k["options"], key=lambda o: (o["part_number"], o.get("label", "")))
            body.append(f'<h3>{h(KIND_NAMES.get(kind, kind))} <span class="sub">({len(opts)})</span></h3>')
            body.append('<table><thead><tr><th>Part number</th><th>CVN</th><th>Fits</th><th class="num">Size</th><th class="num">Reads</th><th>GM record</th><th>File</th></tr></thead><tbody>')
            for o in opts:
                link = f'<a href="library/{h(o["file"])}">{h(o["id"][:10])}&hellip;</a>' if o["available"] else "not published"
                body.append(f'<tr><td>{h(o["part_number"])}</td><td>{h(o.get("cvn") or "")}</td><td>{h(o.get("label") or "")}</td>'
                            f'<td class="num">{o["length"]:,}</td><td class="num">{o["reads"]}</td><td>{h(o.get("gm_record") or "")}</td><td>{link}</td></tr>')
                listed += 1
            body.append("</tbody></table>")
        body.append("</section>")
    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Segment library - Tuning Files Archive</title>
<link rel="stylesheet" href="style.css">
<style>{PAGE_STYLE}</style>
</head>
<body>
<header>
  <h1>Segment library</h1>
  <p class="tagline">The calibration and program segments taken from the archive's stock BINs, listed under their operating system by kind.
    PcmTuner's wizard builds a BIN from these. <a href="index.html">&larr; Back to the archive</a></p>
</header>
<main>
  <p>{listed} segments under {len(manifests)} operating systems. A segment is listed once per operating system it can be used with; the same bytes can
     appear under more than one. <strong>Reads</strong> is how many stock reads in the archive contain that exact segment. <strong>GM record</strong> says
     whether its bytes match GM's own record for that part number. A segment is not an endorsement that a combination runs well together:
     check what you build before it goes near a PCM.</p>
  <p class="toc">Jump to: {toc}</p>
  {chr(10).join(body)}
  <p id="generated">Generated {h(idx["generated"])} from the published library (<a href="library/index.json">library/index.json</a>).</p>
</main>
</body>
</html>
"""
    Path(out_html).write_text(page, encoding="utf-8", newline="\n")
    return listed


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--with-bytes", action="store_true", help="write each listed stock segment's bytes as segments/<sha256>.bin")
    ap.add_argument("--os", help="one OS id only")
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args()
    if not INDEX.exists():
        sys.exit("catalog/index.json not found: run python build_catalog.py first")
    index = json.loads(INDEX.read_text(encoding="utf-8"))
    made, available = write_library(index, a.out, FILES, a.os, a.with_bytes)
    problems = verify_library(a.out)
    print(f"{len(made)} OS manifests in {a.out}" + (f", {len(available)} segment files" if a.with_bytes else ""), file=sys.stderr)
    for p in problems:
        print("PROBLEM: " + p, file=sys.stderr)
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
