"""segdb.py -- PROTOTYPE: the segment library as an SQLite file, plus a per-OS seeding report.

    python build_catalog.py              # writes catalog/index.json first
    python segdb.py                      # catalog/segments.sqlite (no segment bytes) and the report on stdout
    python segdb.py --with-bytes         # also stores each stock segment's bytes once, by sha256 (for assembling a file)
    python segdb.py --os 12587603        # the report for one OS only

It is derived entirely from catalog/index.json (and, with --with-bytes, the BINs under files/), so it is rebuilt, never edited. Nothing
here is published yet and nothing in CI runs it. No VIN is read or stored; segments never include the identity block (spec/SEGMENTS.md).

The swap rule the tables encode: a segment can go into a target image when it has the same kind AND the same layout (start, end, image
size) -- `compat_key`. The same OS implies the same layout, but so can a different OS, and the same bytes are one segment however many OSes
they were seen under.

Seeding rating (a heuristic, printed with its numbers so it can be argued with): for an OS, over its STOCK reads, the share of
observations not explained by a one-off variant -- Good-Turing coverage 1 - f1/n, where n is the number of stock BINs and f1 the number
of variants of that kind seen in exactly one of them. High coverage means the next read is unlikely to bring a variant we have not seen.
"""
import argparse
import hashlib
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INDEX = ROOT / "catalog" / "index.json"
DB = ROOT / "catalog" / "segments.sqlite"
FILES = ROOT / "files"
CHOICE_KINDS = ("EngineCal", "TransCal")          # what a user picks; the rating is judged on these
KINDS = ("OS", "EngineCal", "EngineDiag", "TransCal", "TransDiag", "Fuel", "System", "Speedometer")

SCHEMA = """
CREATE TABLE bins(path TEXT PRIMARY KEY, os_id TEXT, family TEXT, type TEXT, sha256 TEXT, vehicle TEXT, years TEXT, engine TEXT,
                  transmission TEXT, author TEXT, file_check TEXT, cvn TEXT);
CREATE TABLE segments(id TEXT PRIMARY KEY, kind TEXT, part_number TEXT, part_number_decimal TEXT, cvn TEXT, gm_record TEXT,
                      modified INTEGER, engine TEXT, transmission TEXT, family TEXT, length INTEGER, checksum_ok INTEGER,
                      needs_metadata INTEGER);
-- where the bytes sat in THIS bin (index.json carries it per sighting). The same bytes can sit at different addresses under different
-- OSes, so the placement belongs to the sighting, not to the segment.
CREATE TABLE sightings(segment_id TEXT REFERENCES segments(id), bin_path TEXT REFERENCES bins(path), os_id TEXT, ranges TEXT,
                       image_size INTEGER, compat_key TEXT);
CREATE TABLE segment_bytes(id TEXT PRIMARY KEY REFERENCES segments(id), data BLOB);
CREATE INDEX sightings_segment ON sightings(segment_id);
CREATE INDEX sightings_bin ON sightings(bin_path);
CREATE INDEX sightings_compat ON sightings(compat_key);
-- which segments were found together in one BIN: a pairing that exists in a real stock read
CREATE VIEW bin_segments AS
  SELECT s.bin_path, g.kind, g.id AS segment_id, g.part_number_decimal, g.engine, g.transmission, g.modified, b.os_id, b.type
  FROM sightings s JOIN segments g ON g.id = s.segment_id JOIN bins b ON b.path = s.bin_path;
-- the same bytes seen under more than one OS id, and whether they sit at the same address in each (only then can they be swapped)
CREATE VIEW shared_across_os AS
  SELECT s.segment_id, g.kind, COUNT(DISTINCT s.os_id) AS os_count, GROUP_CONCAT(DISTINCT s.os_id) AS os_ids,
         COUNT(DISTINCT s.compat_key) AS layouts
  FROM sightings s JOIN segments g ON g.id = s.segment_id GROUP BY s.segment_id HAVING COUNT(DISTINCT s.os_id) > 1;
"""


def build(index, with_bytes, out=DB):
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    import segments  # the catalogue's own segment reader
    db = sqlite3.connect(out)
    db.executescript(SCHEMA)
    for f in index["files"]:
        if f.get("type") in ("stock", "tune"):
            db.execute("INSERT OR IGNORE INTO bins VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (f["path"], f.get("os_id"), f.get("ecu"), f.get("type"), f.get("sha256"), f.get("vehicle"), f.get("years"),
                        f.get("engine"), f.get("transmission"), f.get("author"), f.get("file_check"), f.get("cvn")))
    known = {r[0] for r in db.execute("SELECT path FROM bins")}
    for s in index["segments"]:
        db.execute("INSERT INTO segments VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (s["id"], s["kind"], s["part_number"], s["part_number_decimal"], s["cvn"], s["gm_record"], int(s["modified"]),
                    s.get("engine"), s.get("transmission"), s.get("family"), s["length"], int(s["checksum_ok"]),
                    int(bool(s.get("needs_metadata")))))
        for x in s["seen_in"]:
            if x["path"] not in known:
                continue
            rs = x["ranges"]
            db.execute("INSERT INTO sightings VALUES(?,?,?,?,?,?)",
                       (s["id"], x["path"], x["os_id"], json.dumps(rs), x["image_size"], f"{s['kind']}|{json.dumps(rs)}|{x['image_size']}"))
    if with_bytes:
        stored = bad = 0
        for s in index["segments"]:
            if s["modified"]:
                continue                                  # the default pool is stock segments only
            for x in s["seen_in"]:
                p = FILES / x["path"]
                if not p.exists():
                    continue
                data = p.read_bytes()
                if not segments.is_p01_p59(data):
                    continue
                raw = segments.body(data, segments.ranges(data)[s["kind"]])
                if hashlib.sha256(raw).hexdigest() == s["id"]:
                    db.execute("INSERT INTO segment_bytes VALUES(?,?)", (s["id"], raw))
                    stored += 1
                    break
                bad += 1
        print(f"segment bytes stored: {stored} (a byte range that did not hash to its id: {bad})", file=sys.stderr)
    db.commit()
    return db


def coverage(db, os_id):
    """{kind: {variants, singletons, reads, coverage}} over the OS's stock BINs, stock (unmodified) segments only."""
    reads = [r[0] for r in db.execute("SELECT path FROM bins WHERE os_id=? AND type='stock'", (os_id,))]
    out = {}
    for kind in KINDS:
        rows = db.execute("SELECT segment_id, COUNT(DISTINCT bin_path) FROM bin_segments WHERE os_id=? AND type='stock' AND kind=? "
                          "AND modified=0 GROUP BY segment_id", (os_id, kind)).fetchall()
        n = len(reads)
        f1 = sum(1 for _, c in rows if c == 1)
        out[kind] = {"variants": len(rows), "singletons": f1, "reads": n, "coverage": (1 - f1 / n) if n else 0.0}
    return reads, out


def rating(reads, cov):
    n = len(reads)
    if not any(cov[k]["variants"] for k in CHOICE_KINDS):
        return "no segments (not a P01/P59)"
    if n < 3:
        return "thin"
    c = min(cov[k]["coverage"] for k in CHOICE_KINDS if cov[k]["variants"])
    return "well seeded" if c >= 0.9 else "partly seeded" if c >= 0.7 else "thin"


def determines(db, os_id, a, b):
    """Within the OS's stock BINs: does each variant of `a` always come with the same variant of `b`? -> (pairs, a_variants)"""
    rows = db.execute(
        "SELECT x.segment_id, y.segment_id FROM bin_segments x JOIN bin_segments y ON x.bin_path=y.bin_path "
        "WHERE x.os_id=? AND x.type='stock' AND x.kind=? AND y.kind=? AND x.modified=0 AND y.modified=0", (os_id, a, b)).fetchall()
    pairs = set(rows)
    return len(pairs), len({r[0] for r in rows}), len({r[1] for r in rows})


def report(db, only=None):
    oses = [r[0] for r in db.execute("SELECT DISTINCT os_id FROM bins WHERE os_id IS NOT NULL ORDER BY os_id")]
    if only:
        oses = [o for o in oses if o == only]
    lines = ["# Segment library report", ""]
    nseg, nbin = db.execute("SELECT COUNT(*) FROM segments").fetchone()[0], db.execute("SELECT COUNT(*) FROM bins").fetchone()[0]
    nmod = db.execute("SELECT COUNT(*) FROM segments WHERE modified=1").fetchone()[0]
    lines += [f"{nbin} BINs, {nseg} distinct segments ({nmod} modified, kept out of the stock pool).", ""]
    lines += ["## Seeding by OS", "", "| OS | family | stock reads | donors | EngineCal variants (singletons) | TransCal variants (singletons) | coverage E / T | rating |",
              "|---|---|---|---|---|---|---|---|"]
    rated = []
    for o in oses:
        reads, cov = coverage(db, o)
        if not reads:
            continue
        donors = db.execute("SELECT COUNT(DISTINCT author) FROM bins WHERE os_id=? AND type='stock'", (o,)).fetchone()[0]
        fam = ",".join(r[0] for r in db.execute("SELECT DISTINCT family FROM bins WHERE os_id=?", (o,)))
        e, t = cov["EngineCal"], cov["TransCal"]
        rt = rating(reads, cov)
        rated.append(rt)
        lines.append(f"| {o} | {fam} | {len(reads)} | {donors} | {e['variants']} ({e['singletons']}) | {t['variants']} ({t['singletons']}) | "
                     f"{e['coverage']:.2f} / {t['coverage']:.2f} | **{rt}** |")
    c = Counter(rated)
    lines += ["", "Rating: well seeded = coverage >= 0.90 on both EngineCal and TransCal with 3+ stock reads; partly = >= 0.70; else thin. "
              "Coverage = 1 - singletons/reads (Good-Turing). A donor is a distinct `author`, so several reads from one poster are not "
              "independent evidence. " + ", ".join(f"{k}: {v}" for k, v in sorted(c.items())) + ".", ""]

    lines += ["## Segments shared between OS ids", ""]
    rows = db.execute("SELECT kind, segment_id, os_ids, layouts FROM shared_across_os ORDER BY kind").fetchall()
    lines += ["The same bytes under more than one OS id. They can be swapped between those OSes only if they sit at the same address in each "
              "(the layout rule, spec/SEGMENTS.md section 2).", ""]
    for kind, sid, ids, nl in rows:
        pn = db.execute("SELECT part_number_decimal, modified FROM segments WHERE id=?", (sid,)).fetchone()
        lines.append(f"- {kind} {pn[0]} ({'modified' if pn[1] else 'stock'}): OS {ids} - "
                     + ("same address in each: swappable" if nl == 1 else f"{nl} different addresses: NOT swappable between them"))
    if not rows:
        lines.append("none")

    layouts = db.execute("SELECT os_id, SUBSTR(compat_key, 1, INSTR(compat_key, '|') - 1) AS kind, COUNT(DISTINCT compat_key) FROM sightings "
                         "GROUP BY os_id, kind HAVING COUNT(DISTINCT compat_key) > 1").fetchall()
    lines += ["", "## OS ids whose BINs disagree on a segment's layout (would break the same-layout swap rule)", ""]
    lines += [f"- OS {o} {k}: {n} different layouts" for o, k, n in layouts] or ["none"]

    for o in oses:
        reads, cov = coverage(db, o)
        if len(reads) < 3 or (only is None and o not in ("12587603",)):
            continue
        lines += ["", f"## OS {o}: what each choice is", ""]
        for kind in CHOICE_KINDS:
            rows = db.execute(
                "SELECT g.part_number_decimal, COALESCE(g.engine, g.transmission, ''), g.cvn, g.gm_record, COUNT(DISTINCT s.bin_path) "
                "FROM sightings s JOIN segments g ON g.id=s.segment_id JOIN bins b ON b.path=s.bin_path "
                "WHERE b.os_id=? AND b.type='stock' AND g.kind=? AND g.modified=0 GROUP BY g.id ORDER BY g.part_number_decimal", (o, kind)).fetchall()
            lines += [f"**{kind}** ({len(rows)} stock variants)", "", "| part | label | CVN | GM record | stock reads |", "|---|---|---|---|---|"]
            lines += [f"| {p} | {lbl} | {cvn} | {rec} | {n} |" for p, lbl, cvn, rec, n in rows]
            lines.append("")
        lines += ["**Do the other segments follow the engine calibration?** Over this OS's stock reads: for each kind, how many "
                  "distinct (engine cal, kind) pairs there are against how many engine cals. Equal means that kind is decided by the engine "
                  "calibration; more means it varies independently and any combination is a guess.", "",
                  "| kind | variants | engine cals | (engine cal, kind) pairs | kind decided by engine cal? | engine cal decided by kind? |", "|---|---|---|---|---|---|"]
        for k in ("EngineDiag", "Fuel", "System", "Speedometer", "TransCal", "TransDiag"):
            pairs, ea, kb = determines(db, o, "EngineCal", k)
            lines.append(f"| {k} | {kb} | {ea} | {pairs} | {'yes' if pairs == ea else 'no'} | {'yes' if pairs == kb else 'no'} |")
        lines += ["", "**Engine and transmission pairings actually seen together in one stock BIN:**", ""]
        rows = db.execute(
            "SELECT e.part_number_decimal, COALESCE(e.engine,''), t.part_number_decimal, COUNT(DISTINCT e.bin_path) FROM bin_segments e "
            "JOIN bin_segments t ON t.bin_path=e.bin_path WHERE e.os_id=? AND e.type='stock' AND e.kind='EngineCal' AND t.kind='TransCal' "
            "AND e.modified=0 AND t.modified=0 GROUP BY e.segment_id, t.segment_id ORDER BY 1,3", (o,)).fetchall()
        lines += [f"- engine {ep} ({el}) + transmission {tp}: {n} read(s)" for ep, el, tp, n in rows]
        eng = len({r[0] for r in rows}); trn = len({r[2] for r in rows})
        lines += ["", f"{eng} engine calibrations x {trn} transmission calibrations = {eng * trn} possible pairings; {len(rows)} seen together."]
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--with-bytes", action="store_true", help="store each stock segment's bytes (by sha256) in segment_bytes")
    ap.add_argument("--os", help="report on one OS id only")
    ap.add_argument("--out", type=Path, default=DB)
    a = ap.parse_args()
    if not INDEX.exists():
        sys.exit("catalog/index.json not found: run python build_catalog.py first")
    sys.path.insert(0, str(ROOT))
    db = build(json.loads(INDEX.read_text(encoding="utf-8")), a.with_bytes, a.out)
    text = report(db, a.os)
    (a.out.parent / "segments-report.md").write_text(text, encoding="utf-8", newline="\n")
    sys.stdout.reconfigure(encoding="utf-8")
    print(text)
    print(f"database: {a.out} ({a.out.stat().st_size // 1024} KB)", file=sys.stderr)


if __name__ == "__main__":
    main()
