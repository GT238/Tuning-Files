"""Derive segments from every P01/P59 BIN in the archive and report what falls out. READ-ONLY: writes nothing.

This tests the assumptions in SEGMENTS.md against the real files before any build code exists.

    python spec/derive_segments.py            # summary
    python spec/derive_segments.py --detail   # every segment of every BIN
"""
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import cvn  # noqa: E402

KINDS = ["EngineCal", "EngineDiag", "TransCal", "TransDiag", "Fuel", "System", "Speedometer"]
NEEDS_ENGINE = {"EngineCal", "EngineDiag"}
NEEDS_TRANS = {"TransCal", "TransDiag"}
VIN = re.compile(rb"[A-HJ-NPR-Z0-9]{17}")


def u32(b, a):
    return int.from_bytes(b[a:a + 4], "big")


def ranges_of(data):
    """{kind: [(start, end)]} with start = the checksum word and end inclusive, from the image's own segment table."""
    os_end = u32(data, 0x510)
    out = {"OS": [(0, 0x3FFF), (0x20000, os_end)]}
    for i, kind in enumerate(KINDS):
        p = 0x514 + 8 * i
        out[kind] = [(u32(data, p), u32(data, p + 4))]
    return out


def checksums(data):
    """[(name, stored, computed)] for the 8 table entries, the same rule as PCM Hammer's FileValidator (and PcmTuner): the stored
    word is 0 - (16-bit sum of the segment's words, skipping its own checksum word and the unprogrammed area 0x4000-0x1FFFF)."""
    out = []
    for seg, name in enumerate(["OS"] + KINDS):
        raw_start, end = u32(data, 0x50C + 8 * seg), u32(data, 0x50C + 8 * seg + 4)
        cs_addr = 0x500 if raw_start == 0 else raw_start
        addr = 0 if raw_start == 0 else raw_start + 2
        total = 0
        while addr <= end:
            if addr == cs_addr:
                addr += 2
                continue
            if addr == 0x4000:
                addr = 0x20000
                continue
            if addr + 1 >= len(data):
                break
            total = (total + (data[addr] << 8 | data[addr + 1])) & 0xFFFF
            addr += 2
        out.append((name, int.from_bytes(data[cs_addr:cs_addr + 2], "big"), (0 - total) & 0xFFFF))
    return out


def body(data, rs):
    return b"".join(data[s:e + 1] for s, e in rs)


def identity_class(data):
    block = data[0x4000:0x8000]
    if len(set(block)) == 1 and block[0] == 0xFF:
        return "blank"
    if any(VIN.fullmatch(data[a:a + 17]) and not len(set(data[a:a + 17])) == 1 for a in (0x4021, 0x6021)):
        return "present"
    return "filler"


def main(detail):
    index = json.load(open(ROOT / "catalog" / "index.json", encoding="utf-8"))
    parents = [f for f in index["files"] if f["name"].lower().endswith(".bin")]
    pool = {}                       # segment id -> entry
    skipped = []
    ident = defaultdict(list)
    ref = cvn.load_reference()
    bad_sum, verdicts, derived = [], defaultdict(list), []
    for f in parents:
        data = (ROOT / "files" / f["path"]).read_bytes()
        segs = cvn.p01_p59_segments(data)
        if segs is None:
            skipped.append((f["path"], "not a P01/P59 layout, or the table is unreadable"))
            continue
        ident[identity_class(data)].append(f["path"])
        for name, stored, computed in checksums(data):
            if stored != computed:
                bad_sum.append((f["path"], name, stored, computed))
        chk = cvn.check(data, ref)
        verdicts[chk["status"]].append(f["path"])
        for sg in chk["segments"]:
            if sg["result"] == "modified":
                derived.append((f["path"], sg["name"], sg["pn"], sg["cvn"], sg.get("expected")))
        rs = ranges_of(data)
        names = ["OS"] + KINDS
        cvn_by_name = {n: (pn, c) for n, pn, c in zip(names, [s[1] for s in segs], [s[2] for s in segs])}
        for kind in names:
            sid = hashlib.sha256(body(data, rs[kind])).hexdigest()
            e = pool.setdefault(sid, {"kind": kind, "ranges": rs[kind], "part": cvn_by_name[kind][0], "cvn": cvn_by_name[kind][1],
                                      "family": f.get("ecu"), "size": len(data), "seen_in": [], "engines": set(), "trans": set()})
            e["seen_in"].append((f.get("os_id"), f["path"]))
            if f.get("engine"):
                e["engines"].add(f["engine"])
            if f.get("transmission"):
                e["trans"].add(f["transmission"])

    print(f"BINs in the archive: {len(parents)}; derived from: {len(parents) - len(skipped)}; skipped: {len(skipped)}")
    for p, why in skipped:
        print(f"  skipped  {p}  ({why})")
    print(f"Identity block of the derived BINs: " + ", ".join(f"{k} {len(v)}" for k, v in sorted(ident.items())))
    for p in ident.get("present", []):
        print(f"  VIN present: {p}")

    print()
    print(f"Checksums (stored word vs computed, per PCM Hammer's rule): {len(bad_sum)} segment(s) wrong across {len({b[0] for b in bad_sum})} BIN(s)")
    for path, name, st, co in bad_sum:
        print(f"  {name:<12} stored {st:04X} computed {co:04X}  {path}")
    print("GM verdict per BIN: " + ", ".join(f"{k} {len(v)}" for k, v in sorted(verdicts.items())))
    for path, name, pn, c, exp in derived:
        print(f"  MODIFIED {name} {pn} cvn {c} expected {exp}  {path}")

    total = sum(len(e["seen_in"]) for e in pool.values())
    print(f"\nSegment instances: {total}; distinct segments (by bytes): {len(pool)}")
    by_kind = defaultdict(lambda: [0, 0])
    for e in pool.values():
        by_kind[e["kind"]][0] += 1
        by_kind[e["kind"]][1] += len(e["seen_in"])
    print(f"{'kind':<12}{'distinct':>9}{'instances':>10}   shared by more than one BIN")
    for k in ["OS"] + KINDS:
        d, n = by_kind[k]
        shared = sum(1 for e in pool.values() if e["kind"] == k and len(e["seen_in"]) > 1)
        print(f"{k:<12}{d:>9}{n:>10}   {shared}")

    print("\nMissing metadata (would be flagged needs_metadata):")
    miss = 0
    for sid, e in pool.items():
        if (e["kind"] in NEEDS_ENGINE and not e["engines"]) or (e["kind"] in NEEDS_TRANS and not e["trans"]):
            miss += 1
            print(f"  {e['kind']:<10} {e['part']}  seen in {len(e['seen_in'])} BIN(s): {e['seen_in'][0][1]}")
    print(f"  {miss} segment(s)")

    print("\nDoes one part number always carry the same engine / transmission? (reliability of a part-number map)")
    by_pn = defaultdict(lambda: defaultdict(set))
    for e in pool.values():
        if e["kind"] in NEEDS_ENGINE:
            by_pn[("engine", e["part"])]["v"] |= e["engines"]
        if e["kind"] in NEEDS_TRANS:
            by_pn[("trans", e["part"])]["v"] |= e["trans"]
    agree = disagree = single = 0
    for (what, pn), d in sorted(by_pn.items()):
        if len(d["v"]) > 1:
            disagree += 1
            print(f"  {what} cal {pn}: {sorted(d['v'])}")
        else:
            agree += 1
    print(f"  part numbers: {agree} consistent, {disagree} with conflicting labels")

    print("\nSame bytes, different position (would break 'same ranges' compatibility):")
    pos = defaultdict(set)
    for e in pool.values():
        pos[(e["kind"], e["part"], e["cvn"])].add(tuple(e["ranges"]))
    odd = 0
    for key, v in pos.items():
        if len(v) > 1:
            odd += 1
            print(f"  {key}: {sorted(v)}")
    print(f"  {odd} case(s)")

    print("\nSame part number, different bytes (a modified or re-released calibration):")
    cvns = defaultdict(set)
    for e in pool.values():
        cvns[(e["kind"], e["part"])].add(e["cvn"])
    n = 0
    for key, v in cvns.items():
        if len(v) > 1:
            n += 1
            print(f"  {key}: CVNs {sorted(v)}")
    print(f"  {n} case(s)")

    print("\nOS ids in the archive per family vs. segments they could take from other OSes (same kind, same ranges):")
    fits = defaultdict(set)
    for e in pool.values():
        for os_id, _ in e["seen_in"]:
            fits[(e["kind"], tuple(e["ranges"]), e["size"])].add(os_id)
    for k in ["OS"] + KINDS:
        groups = [v for (kind, _, _), v in fits.items() if kind == k]
        print(f"  {k:<12}{len(groups)} range group(s); OS ids per group: {sorted(len(g) for g in groups)}")

    if detail:
        print()
        for sid, e in sorted(pool.items(), key=lambda kv: (kv[1]["kind"], kv[1]["part"])):
            print(f"{e['kind']:<12}{e['part']} {e['cvn']}  x{len(e['seen_in'])}  eng={sorted(e['engines'])} trans={sorted(e['trans'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main("--detail" in sys.argv))
