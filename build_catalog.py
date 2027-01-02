#!/usr/bin/env python3
"""
build_catalog.py -- generate a static, searchable catalog of ECU/PCM tuning files.

Walks files/, merges human-curated metadata.yaml, computes SHA-256 checksums,
verifies claimed OS/CAL IDs against the bin contents, detects byte-identical
duplicates, and emits a static website (catalog/) with a JSON search index.

Usage:
    python build_catalog.py                    # build from project root
    python build_catalog.py --meta other.yaml  # alternate metadata file

Only dependency: PyYAML   (pip install pyyaml)
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import cvn  # cvn.py, next to this file: factory CVN check for GM calibration segments
import segments  # segments.py, next to this file: derive segments from P01/P59 BINs (spec/SEGMENTS.md)
import library  # library.py, next to this file: the published segment library a tool builds a BIN from (spec/SEGMENTS.md section 10)
import vin  # vin.py, next to this file: what a BIN's own VIN says about the vehicle (spec/vin_rules.json)

try:
    import yaml
except ImportError:
    sys.exit("PyYAML is required. Install it with:  pip install pyyaml")

META_FIELDS = [
    "type", "manufacturer", "ecu", "module", "os_id", "cal_id",
    "vehicle", "engine", "years", "transmission",
    "description", "source", "source_url", "author", "aliases", "xdf", "tools", "tags",
    "file_check", "file_check_date", "reports", "verified", "notes", "duplicate_of",
]

VALID_TYPES = {"stock", "tune", "xdf", "tool", "doc", "other"}

# What PCM Hammer's own file check said about a bin: valid (a sound image, checksums right), invalid, or
# not-supported (a kind of file it does not check). This says nothing about whether the file was ever used in a car.
VALID_FILE_CHECKS = {"valid", "invalid", "not-supported"}

# Reports from people who used a file: a list of {who, date, vehicle, result, note} on a metadata entry.
# Self-reported, so the site shows them as reports and never as a guarantee.
VALID_REPORT_RESULTS = {"worked", "problem"}

def norm(p):
    return p.replace("\\", "/").strip().strip("/")


def load_tools(path):
    """The tools list (tools.yaml): each tool described once, linked from the files that need it.

    A file's `tools` field may name a tool by its id from this list, a path under files/, or a web address.
    A tool with `families` is linked automatically to files of those ECU families (and `types`).
    """
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        tools = (yaml.safe_load(f) or {}).get("tools", []) or []
    good = []
    for t in tools:
        if not isinstance(t, dict) or not t.get("id") or not t.get("name") or not t.get("url"):
            print(f"  WARNING: tools.yaml entry needs id, name and url: {t}")
            continue
        good.append(t)
    return good


def load_metadata(path):
    if not path.exists():
        print(f"NOTE: {path.name} not found -- continuing with no metadata.")
        return {}
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    entries = {}
    for e in data.get("files", []):
        p = e.get("path")
        if not p:
            print(f"  WARNING: metadata entry missing 'path': {e}")
            continue
        entries[norm(p)] = e
    return entries


def scan_files(files_dir):
    found = {}
    if not files_dir.exists():
        return found
    for p in sorted(files_dir.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(files_dir).as_posix()
        if any(part.startswith(".") or part.startswith("_") for part in rel.split("/")):
            continue  # skip .gitkeep, _inbox/ (submission drop zone) etc.
        found[norm(rel)] = p
    return found


def git_dates(files_dir):
    """Date of the last commit that touched each file, keyed by path relative to files_dir.

    A fresh checkout (as in the Publish site workflow) gives every file the same modification time,
    so the commit date is what says when a file was added or changed. Needs the full history
    (actions/checkout with fetch-depth: 0). Files git does not know about fall back to their mtime.
    """
    try:
        out = subprocess.run(
            ["git", "-c", "core.quotepath=off", "-C", str(files_dir), "log",
             "--relative", "--name-only", "--format=%x00%cI", "--", "."],
            capture_output=True, text=True, encoding="utf-8", check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return {}
    dates, current = {}, None
    for line in out.splitlines():
        if line.startswith("\x00"):
            current = line[1:].strip()
        elif line.strip() and current:
            dates.setdefault(norm(line), current)  # newest commit comes first
    return dates


def build_entries(found, metadata, files_url, commit_dates=None, tools=()):
    tool_ids = {t["id"] for t in tools}
    entries, missing, dangling, id_mismatch = [], [], [], []
    cvn_ref = cvn.load_reference()
    cvn_cand = cvn.load_candidates()
    cvn_modified_stock = []
    segment_pool = {}
    bad_checksum_stock = []
    coded_disagreements = []
    coded_rules = segments.load_coded_rules()
    vin_rules = vin.load_rules()
    multi_xdf = []
    # index archived XDFs by the OS segment of their path (ecu/<osid>/xdf/...)
    xdf_by_os = {}
    for rel, meta in metadata.items():
        if meta.get("type") == "xdf":
            parts = rel.split("/")
            if len(parts) >= 3 and parts[2] not in ("xdf", "tools"):
                xdf_by_os.setdefault(parts[2], []).append(rel)
    for rel, path in sorted(found.items()):
        meta = metadata.get(rel, {})
        st = path.stat()
        data = path.read_bytes()
        e = {
            "path": rel,
            "name": Path(rel).name,
            "size": st.st_size,
            "sha256": hashlib.sha256(data).hexdigest(),
            "modified": (commit_dates or {}).get(rel) or datetime.fromtimestamp(
                st.st_mtime, tz=timezone.utc
            ).isoformat(timespec="seconds"),
            "download_url": files_url.rstrip("/") + "/"
            + "/".join(quote(s) for s in rel.split("/")),
            "needs_metadata": not bool(meta),
        }
        for k in META_FIELDS:
            if k in meta and meta[k] not in (None, ""):
                e[k] = meta[k]
        # link the tools a file of this ECU family needs (tools.yaml `families`), e.g. the P01/P59
        # checksum plugin for P01/P59 BINs and their XDFs
        for tool in tools:
            if (e.get("ecu") in (tool.get("families") or [])
                    and e.get("type") in (tool.get("types") or ["stock", "tune", "xdf"])
                    and tool["id"] not in (e.get("tools") or [])):
                e["tools"] = list(e.get("tools") or []) + [tool["id"]]
                e["tools_suggested"] = True
        # auto-suggest a linked XDF when exactly one archived definition exists
        # for the bin's OS ID (an XDF defines the OS, not the vehicle).
        if (not e.get("xdf") and e.get("type") in ("stock", "tune") and e.get("os_id")):
            cands = [r for r in xdf_by_os.get(e["os_id"], [])
                     if metadata.get(r, {}).get("manufacturer", e.get("manufacturer")) == e.get("manufacturer")]
            if len(cands) == 1:
                e["xdf"] = cands[0]
                e["xdf_suggested"] = True
            elif len(cands) > 1:
                e["xdf_candidates"] = cands
                multi_xdf.append((rel, cands))
        if e.get("type") and e["type"] not in VALID_TYPES:
            print(f"  WARNING: unknown type '{e['type']}' on {rel}")
        if e.get("file_check") and e["file_check"] not in VALID_FILE_CHECKS:
            print(f"  WARNING: unknown file_check '{e['file_check']}' on {rel}")
        for r in e.get("reports") or []:
            if not isinstance(r, dict) or r.get("result") not in VALID_REPORT_RESULTS or not r.get("who"):
                print(f"  WARNING: bad report on {rel} (needs who + result worked|problem): {r}")
            elif r.get("date") is not None:
                r["date"] = str(r["date"])  # YAML reads 2026-11-28 as a date object, JSON needs text
        # verify claimed IDs against bin content (calibration images only --
        # XDFs are XML definitions; their OS attribution comes from the filename)
        for idk in ("os_id", "cal_id"):
            claimed = e.get(idk)
            if claimed and e.get("type") not in ("xdf", "doc", "tool"):
                embedded = str(claimed).encode() in data
                e[idk + "_in_bin"] = embedded
                if not embedded:
                    id_mismatch.append((rel, idk, claimed))
        # factory CVN check: does each calibration segment match GM's record for its part number?
        if e.get("type") in ("stock", "tune"):
            v = cvn.check(data, cvn_ref, cvn_cand)
            if v is not None:
                e["cvn"] = v["status"]
                e["cvn_segments"] = v["segments"]
                if v["status"] == "modified" and e.get("type") == "stock":
                    cvn_modified_stock.append(rel)
        # engine and transmission as the calibration itself states them (spec/coded_fields.json). A label nobody entered is filled in and marked
        # as read from the calibration; one somebody entered is kept, and a disagreement is reported (and fails CI), never overwritten.
        if e.get("type") in ("stock", "tune"):
            coded = segments.coded_fields(data, coded_rules)
            if coded:
                e["calibration_says"] = coded
                for key, label in coded.items():
                    if not e.get(key):
                        e[key] = label
                        e[key + "_from"] = "calibration"
                    elif not segments.labels_agree(e[key], label):
                        coded_disagreements.append({"path": rel, "field": key, "entry": e[key], "calibration": label})
        # what the BIN's own VIN says (make, model year, engine) against the entry's vehicle, years and engine. The VIN is never stored:
        # only the three decoded facts and the result. A year nobody entered is filled in from the VIN and marked as such.
        if e.get("type") in ("stock", "tune"):
            coded_now = e.get("calibration_says")
            v = vin.check(data, e, vin_rules, coded_now)
            if v["status"] != "none":
                if not e.get("years") and v["says"].get("year"):
                    e["years"] = str(v["says"]["year"])
                    e["years_from"] = "vin"
                e["vin_check"] = v["status"]
                e["vin_says"] = v["says"]
                e["vin_masked"] = v["masked"]
                if v["problems"]:
                    e["vin_problems"] = v["problems"]
        # segments: read out of the BIN, never uploaded (spec/SEGMENTS.md)
        if e.get("type") in ("stock", "tune"):
            d = segments.derive(data, e, rel, e["sha256"])
            if d is not None:
                e["identity"] = d["identity"]
                e["segment_checksums"] = d["checksums"]
                segments.merge(segment_pool, d["segments"])
                if d["checksums"] == "bad" and e.get("type") == "stock":
                    bad_checksum_stock.append(rel)
        if e.get("xdf") and norm(e["xdf"]) not in found:
            dangling.append((rel, e["xdf"]))
        for t in (e.get("tools") or []):
            if t not in tool_ids and not t.startswith(("https://", "http://")) and norm(t) not in found:
                dangling.append((rel, t))
        entries.append(e)
        if not meta:
            missing.append(rel)
    return entries, missing, dangling, id_mismatch, multi_xdf, cvn_modified_stock, segment_pool, bad_checksum_stock, coded_disagreements


def find_duplicates(entries):
    """Flag byte-identical files; first non-'(1)' name becomes canonical."""
    by_hash = {}
    for e in entries:
        by_hash.setdefault(e["sha256"], []).append(e)
    groups = []
    for group in by_hash.values():
        if len(group) > 1:
            group.sort(key=lambda e: ("(1)" in e["name"], e["path"]))
            canonical = group[0]
            for e in group[1:]:
                e["duplicate_of"] = canonical["path"]
            groups.append([e["path"] for e in group])
    return groups


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent))
    ap.add_argument("--files-dir", default="files")
    ap.add_argument("--meta", default="metadata.yaml")
    ap.add_argument("--tools", default="tools.yaml")
    ap.add_argument("--templates", default="templates")
    ap.add_argument("--out", default="catalog")
    ap.add_argument("--files-url", default="/files/")
    ap.add_argument("--base-url", default="",
                    help="site base path when served from a subdirectory (e.g. GitHub Pages /Tuning-Files)")
    ap.add_argument("--report-url", default="",
                    help="base URL of the 'I used this file' issue form (default: derived from --submit-url when that is a GitHub issues page)")
    ap.add_argument("--submit-url", default="/submit",
                    help="where the Submit button points (e.g. GitHub issues when no Flask app is deployed)")
    ap.add_argument("--no-segment-files", action="store_true",
                    help="publish the segment library's manifests but not the segment files (each option then says available: false)")
    a = ap.parse_args()

    root = Path(a.root)
    files_dir = root / a.files_dir
    meta_path = root / a.meta
    tpl_dir = root / a.templates
    out_dir = root / a.out

    files_dir.mkdir(parents=True, exist_ok=True)

    metadata = load_metadata(meta_path)
    tools = load_tools(root / a.tools)
    found = scan_files(files_dir)
    base = a.base_url.rstrip("/")
    files_url_full = base + a.files_url
    entries, missing, dangling, id_mismatch, multi_xdf, cvn_modified_stock, segment_pool, bad_checksum_stock, coded_disagreements = build_entries(found, metadata, files_url_full, git_dates(files_dir), tools)
    dup_groups = find_duplicates(entries)
    orphans = sorted(set(metadata) - set(found))

    out_dir.mkdir(parents=True, exist_ok=True)

    index = {
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "count": len(entries),
        "files_url": files_url_full,
        "submit_url": a.submit_url,
        "report_url": a.report_url or (a.submit_url.rstrip("/") + "/new" if a.submit_url.rstrip("/").endswith("/issues") else ""),
        "tools": tools,
        "files": entries,
        "segments": sorted(segment_pool.values(), key=lambda s: (s["kind"], s["part_number"], s["id"])),
        "checks": {"coded_field_disagreements": coded_disagreements,
                   "vin_flags": [{"path": e["path"], "problems": e["vin_problems"]} for e in entries if e.get("vin_problems")]},
    }
    (out_dir / "index.json").write_text(
        json.dumps(index, indent=1, ensure_ascii=False), encoding="utf-8"
    )

    # The segment library: what PcmTuner's wizard reads to put a BIN together. Derived from the index just written, never edited.
    lib_made, lib_files = library.write_library(index, out_dir / "library", files_dir, None, not a.no_segment_files)
    lib_problems = library.verify_library(out_dir / "library")
    seg_page_rows = library.write_segments_page(out_dir / "library", out_dir / "segments.html")

    with open(out_dir / "sha256sums.txt", "w", encoding="utf-8", newline="\n") as f:
        for e in entries:
            f.write(f'{e["sha256"]}  {e["path"]}\n')

    for name in ("index.html", "app.js", "style.css"):
        src = tpl_dir / name
        if src.exists():
            shutil.copy2(src, out_dir / name)

    # ---- summary ----
    types = Counter(e.get("type", "unspecified") for e in entries)
    makers = Counter(e.get("manufacturer", "?") for e in entries)
    total_mb = sum(e["size"] for e in entries) / (1024 * 1024)
    print(f"Catalog built: {len(entries)} files ({total_mb:.1f} MB) -> {out_dir}/")
    print("  by type: " + (", ".join(f"{k}={v}" for k, v in sorted(types.items())) or "-"))
    print("  makers:  " + (", ".join(f"{k}={v}" for k, v in sorted(makers.items())) or "-"))
    print(f"  Segment library: {len(lib_made)} OS manifest(s), {len(lib_files)} segment file(s) -> {out_dir}/library/"
          + (" (segment files not published)" if a.no_segment_files else ""))
    print(f"  Segments page: {seg_page_rows} segment(s) listed -> {out_dir}/segments.html")
    for p in lib_problems:
        print(f"  SEGMENT LIBRARY PROBLEM: {p}")
    if dup_groups:
        print(f"\nByte-identical duplicate groups ({len(dup_groups)}):")
        for g in dup_groups:
            print(f"  canonical: {g[0]}")
            for d in g[1:]:
                print(f"    duplicate: {d}")
    if missing:
        print(f"\nFiles MISSING metadata ({len(missing)}):")
        for m in missing:
            print(f"  - {m}")
    if id_mismatch:
        print(f"\nClaimed IDs NOT found embedded in bin ({len(id_mismatch)}):")
        for rel, idk, val in id_mismatch:
            print(f"  - {rel}: {idk}={val}")
    if orphans:
        print(f"\nMetadata entries with NO matching file ({len(orphans)}):")
        for o in orphans:
            print(f"  - {o}")
    if dangling:
        print("\nDangling XDF/tools references (target not in archive):")
        for src_, tgt in dangling:
            print(f"  - {src_} -> {tgt}")
    if multi_xdf:
        print(f"\nBins with MULTIPLE candidate XDFs for their OS (no auto-link - pick manually):")
        for rel, cands in multi_xdf:
            print(f"  - {rel}: {', '.join(cands)}")
    if cvn_modified_stock:
        print(f"\nFiles typed 'stock' whose segments DIFFER from GM's CVN record ({len(cvn_modified_stock)}) - not stock:")
        for rel in cvn_modified_stock:
            print(f"  - {rel}")
    if segment_pool:
        by_kind = Counter(s["kind"] for s in segment_pool.values())
        print(f"  Segments: {len(segment_pool)} distinct (" + ", ".join(f"{k}={by_kind[k]}" for k in segments.ALL_KINDS if by_kind[k]) + ")")
        # Placement is per sighting. The same bytes at different addresses under different OS ids are fine (they just cannot be swapped
        # between those OSes); two BINs of ONE OS with a segment at different addresses means one has a changed segment table.
        moved = [s for s in segment_pool.values() if len({(json.dumps(x["ranges"]), x["image_size"]) for x in s["seen_in"]}) > 1]
        if moved:
            print(f"            {len(moved)} segment(s) seen at different addresses in different BINs (same bytes, not swappable between those)")
        where = defaultdict(set)
        for s in segment_pool.values():
            for x in s["seen_in"]:
                where[(x["os_id"], s["kind"])].add((json.dumps(x["ranges"]), x["image_size"]))
        odd = sorted(k for k, v in where.items() if len(v) > 1)
        if odd:
            print("            WARNING: one OS id with more than one placement for a segment kind (changed segment table?): "
                  + ", ".join(f"{o} {k}" for o, k in odd))
        need = [s for s in segment_pool.values() if s.get("needs_metadata")]
        if need:
            print(f"            {len(need)} need engine/transmission on their BIN's metadata and stay out of the default pool")
    inferred = [e for e in entries if e.get("engine_from") == "calibration" or e.get("transmission_from") == "calibration"]
    if inferred:
        print(f"  Labels read from the calibration itself (spec/coded_fields.json): {len(inferred)} BIN(s)")
    if coded_disagreements:
        print(f"\nBINs whose entry disagrees with what their calibration states ({len(coded_disagreements)}) - the entry or the rule is wrong:")
        for c in coded_disagreements:
            print(f"  {c['path']}: {c['field']} entry '{c['entry']}' vs calibration '{c['calibration']}'")
    vin_checked = Counter(e["vin_check"] for e in entries if e.get("vin_check"))
    if vin_checked:
        print("  VIN:     " + ", ".join(f"{k}={n}" for k, n in sorted(vin_checked.items())) + "  (spec/vin_rules.json)")
    flagged = [e for e in entries if e.get("vin_problems")]
    if flagged:
        print(f"\nBINs whose own VIN disagrees with their entry or their calibration ({len(flagged)}) - for a person to resolve:")
        for e in flagged:
            for p in e["vin_problems"]:
                print(f"  {e['path']}: {p['field']} - entry '{p['entry']}', VIN says '{p['vin_says']}'" + (" (the calibration, not just the label)" if p["calibration"] else ""))
    conflicted = [s for s in segment_pool.values() if s.get("label_conflicts")]
    if conflicted:
        print(f"\nSegments whose BINs disagree about the engine or transmission ({len(conflicted)}) - one of the entries is wrong:")
        for s in conflicted:
            print(f"  {s['kind']} {s['part_number_decimal']}: " + "; ".join(s["label_conflicts"]) + "  (" + ", ".join(x["path"] for x in s["seen_in"]) + ")")
    if bad_checksum_stock:
        print(f"\nFiles typed 'stock' with a segment checksum that does not match ({len(bad_checksum_stock)}) - damaged or edited:")
        for rel in bad_checksum_stock:
            print(f"  {rel}")
    cvn_counts = Counter(e.get("cvn", "not supported") for e in entries if e.get("type") in ("stock", "tune"))
    if cvn_counts:
        print("  CVN:     " + ", ".join(f"{k}={v}" for k, v in sorted(cvn_counts.items())))
    if entries and not missing and not orphans and not dangling and not id_mismatch and not multi_xdf and not cvn_modified_stock:
        print("All metadata checks passed.")
    if lib_problems:
        sys.exit(1)     # the segment library must be consistent: a tool builds BINs from it


if __name__ == "__main__":
    main()
