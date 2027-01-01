"""segments.py -- derive the segments of a P01/P59 image. See spec/SEGMENTS.md.

A segment is never uploaded: it is read out of a BIN that is already in the archive, so it cannot disagree with its parent.
Boundaries follow the spec: absolute offsets, end inclusive, and a segment starts at its checksum word.
Used by build_catalog.py and by spec/derive_segments.py. No third-party dependencies.
"""
import hashlib
import json
import re
from pathlib import Path

import cvn

# The segment table's names, in table order (entry 0 is the OS). cvn.SEGMENT_NAMES lists the same seven after the OS.
KINDS = ["EngineCal", "EngineDiag", "TransCal", "TransDiag", "Fuel", "System", "Speedometer"]
ALL_KINDS = ["OS"] + KINDS
NEEDS_ENGINE = {"EngineCal", "EngineDiag"}
NEEDS_TRANSMISSION = {"TransCal", "TransDiag"}

TABLE = 0x50C           # 8 entries of (start, end), 32-bit big endian
IDENTITY = (0x4000, 0x8000)
VIN_SLOTS = (0x4021, 0x6021)
_VIN = re.compile(rb"[A-HJ-NPR-Z0-9]{17}")
_TRANSLIT = {**{str(i): i for i in range(10)}, **dict(zip("ABCDEFGH", range(1, 9))), **dict(zip("JKLMN", range(1, 6))),
             "P": 7, "R": 9, **dict(zip("STUVWXYZ", [2, 3, 4, 5, 6, 7, 8, 9]))}
_WEIGHTS = [8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2]


def _u32(data, at):
    return int.from_bytes(data[at:at + 4], "big")


_DISPLACEMENT = re.compile(r"(?<![\d.])\d\.\d(?!\d)")
_ENGINE_CODE = re.compile(r"\bL[A-Z]?\d{1,2}\b")            # LQ4, LM7, L33, LS1, LR4, L59
_TRANS_CODE = re.compile(r"\b\d[LR]\d{2}[A-Z]?\b")           # 4L60E, 4L80E, 6L80
_MANUAL = re.compile(r"\bMANUAL\b|\bM[56]\b")               # "6-speed manual", "Manual", "M6"


def label_tokens(label):
    """The facts an engine or transmission label states, as a set: displacement, RPO code, transmission code.
    The labels are free text ("6.0L V8" and "LQ4 6.0L" are the same engine), so they are compared by what they state, not by spelling."""
    text = (label or "").upper()
    out = set()
    out |= {"disp:" + m.group(0) for m in _DISPLACEMENT.finditer(text)}
    out |= {"code:" + m.group(0) for m in _ENGINE_CODE.finditer(text)}
    out |= {"trans:" + m.group(0) for m in _TRANS_CODE.finditer(text)}
    if _MANUAL.search(text):
        out.add("trans:MANUAL")
    return out


def labels_agree(a, b):
    """False only when both labels state something and the two state different things of the same kind."""
    ta, tb = label_tokens(a), label_tokens(b)
    for kind in ("disp:", "code:", "trans:"):
        ka, kb = {t for t in ta if t.startswith(kind)}, {t for t in tb if t.startswith(kind)}
        if ka and kb and not (ka & kb):
            return False
    return True


CODED_RULES_PATH = Path(__file__).resolve().parent / "spec" / "coded_fields.json"


def load_coded_rules(path=None):
    """The rules in spec/coded_fields.json: where each OS's calibration states its own engine and transmission."""
    return json.loads(Path(path or CODED_RULES_PATH).read_text(encoding="utf-8"))["rules"]


def coded_fields(data, rules):
    """{engine, transmission} as the calibration states them, for the keys a rule exists for in this image's OS; None if there are none.
    Offsets are from the start of the segment (its checksum word), so they hold in every OS whose segments sit elsewhere."""
    if cvn.p01_p59_segments(data) is None:
        return None
    os_id = int.from_bytes(data[0x504:0x508], "big")
    rs = ranges(data)
    out = {}
    for r in rules:
        if os_id not in r["osids"]:
            continue
        at = rs[r["segment"]][0][0] + r["offset"]
        if at < len(data):
            label = r["value_map"].get(str(data[at]))
            if label:
                out[r["key"]] = label
    return out or None


def is_p01_p59(data):
    """True if the image is laid out like a P01/P59 (the same test cvn.py uses)."""
    return cvn.p01_p59_segments(data) is not None


def ranges(data):
    """{kind: [(start, end), ...]}. The OS is two ranges; the others are one. `start` is the checksum word."""
    out = {"OS": [(0, 0x3FFF), (0x20000, _u32(data, 0x510))]}
    for i, kind in enumerate(KINDS):
        at = TABLE + 8 * (i + 1)
        out[kind] = [(_u32(data, at), _u32(data, at + 4))]
    return out


def body(data, spans):
    return b"".join(data[s:e + 1] for s, e in spans)


def checksums(data):
    """[(kind, stored, computed)] for the 8 table entries, by PCM Hammer's rule (and PcmTuner's): the stored word is
    0 - (16-bit sum of the segment's words, skipping its own checksum word and the unprogrammed area 0x4000-0x1FFFF)."""
    out = []
    for seg, kind in enumerate(ALL_KINDS):
        raw_start, end = _u32(data, TABLE + 8 * seg), _u32(data, TABLE + 8 * seg + 4)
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
        out.append((kind, int.from_bytes(data[cs_addr:cs_addr + 2], "big"), (0 - total) & 0xFFFF))
    return out


def vin_check_digit_ok(vin):
    try:
        total = sum(_TRANSLIT[c] * w for c, w in zip(vin, _WEIGHTS)) % 11
    except KeyError:
        return False
    return vin[8] == ("X" if total == 10 else str(total))


def identity_class(data):
    """What the identity block (0x4000-0x7FFF) holds, never the VIN itself:
    vin_valid (a VIN with a valid check digit), vin_invalid, blank (all 0xFF) or filler (anything else, e.g. repeated text)."""
    block = data[IDENTITY[0]:IDENTITY[1]]
    if len(block) == IDENTITY[1] - IDENTITY[0] and set(block) == {0xFF}:
        return "blank"
    found = [data[a:a + 17] for a in VIN_SLOTS if _VIN.fullmatch(data[a:a + 17]) and len(set(data[a:a + 17])) > 1]
    if not found:
        return "filler"
    return "vin_valid" if any(vin_check_digit_ok(v.decode("ascii")) for v in found) else "vin_invalid"


def derive(data, meta, rel, sha256):
    """The facts about one P01/P59 BIN: per-segment entries and the checks. None if it is not a P01/P59.

    `meta` is the BIN's catalogue entry (engine, transmission, type, os_id ...). Each segment entry is for ONE parent; the caller
    merges entries with the same `id` (same bytes) into one pool entry with several `seen_in`.
    """
    parts = cvn.p01_p59_segments(data)
    if parts is None:
        return None
    verdict = cvn.check(data, cvn.load_reference())
    rs = ranges(data)
    sums = {k: (s, c) for k, s, c in checksums(data)}
    family = meta.get("ecu")
    modified_parent = meta.get("type") == "tune"
    segs = []
    for kind, (_, pn, c), v in zip(ALL_KINDS, parts, verdict["segments"]):
        raw = body(data, rs[kind])
        stored, computed = sums[kind]
        entry = {
            "id": hashlib.sha256(raw).hexdigest(),
            "kind": kind,
            "part_number": f"{pn:08X}",
            "part_number_decimal": str(pn),
            "cvn": c,
            "gm_record": v["result"],
            "length": len(raw),
            "family": family,
            "checksum_ok": stored == computed,
            # bytes GM never released, or bytes from a tune that GM has no record of. A tune's segment that still matches GM's
            # record is unchanged stock bytes, and any stock parent clears the flag when entries are merged.
            "modified": v["result"] == "modified" or (modified_parent and v["result"] != "match"),
        }
        if v.get("swapped"):
            entry["gm_record_swapped"] = True
        if kind in NEEDS_ENGINE:
            entry["engine"] = meta.get("engine")
            if meta.get("engine_from"):
                entry["engine_from"] = meta["engine_from"]
        if kind in NEEDS_TRANSMISSION:
            entry["transmission"] = meta.get("transmission")
            if meta.get("transmission_from"):
                entry["transmission_from"] = meta["transmission_from"]
        if (kind in NEEDS_ENGINE and not meta.get("engine")) or (kind in NEEDS_TRANSMISSION and not meta.get("transmission")):
            entry["needs_metadata"] = True
        # Where the bytes sat in THIS image. Placement belongs to the sighting, not the segment: the same bytes can sit at different
        # addresses under different OS ids, and only a target with the same address (and image size) can take them.
        entry["seen_in"] = [{"os_id": meta.get("os_id"), "path": rel, "sha256": sha256,
                             "ranges": [list(r) for r in rs[kind]], "image_size": len(data)}]
        segs.append(entry)
    return {"segments": segs, "identity": identity_class(data),
            "checksums": "ok" if all(s["checksum_ok"] for s in segs) else "bad"}


def merge(pool, segs):
    """Fold one BIN's segment entries into `pool` ({id: entry}); the same bytes become one entry with several seen_in."""
    for s in segs:
        have = pool.get(s["id"])
        if have is None:
            pool[s["id"]] = s
            continue
        have["seen_in"].extend(s["seen_in"])
        have["modified"] = have["modified"] and s["modified"]
        for k in ("engine", "transmission"):
            if not have.get(k) and s.get(k):
                have[k] = s[k]
                if s.get(k + "_from"):
                    have[k + "_from"] = s[k + "_from"]
            elif have.get(k) and s.get(k) and not labels_agree(have[k], s[k]):
                # The same bytes, labelled differently by two BINs (or by a BIN and its own calibration): one entry is wrong. Said in the
                # build; never resolved silently.
                conflicts = have.setdefault("label_conflicts", [])
                for label in (have[k], s[k]):
                    if f"{k}: {label}" not in conflicts:
                        conflicts.append(f"{k}: {label}")
            elif have.get(k + "_from") == "calibration" and s.get(k) and not s.get(k + "_from"):
                # A hand-entered label outranks one read from the calibration (they agree, or the conflict above was recorded).
                have[k] = s[k]
                del have[k + "_from"]
        if have.get("needs_metadata") and not (
                (have["kind"] in NEEDS_ENGINE and not have.get("engine"))
                or (have["kind"] in NEEDS_TRANSMISSION and not have.get("transmission"))):
            del have["needs_metadata"]
        have["checksum_ok"] = have["checksum_ok"] and s["checksum_ok"]
