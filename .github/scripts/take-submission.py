#!/usr/bin/env python3
"""
Turn an "Add a file" issue into files in the archive, ready for a pull request.

    python take-submission.py OUT_DIR

Reads the issue from environment variables (set by .github/workflows/take-submission.yml):
    ISSUE_NUMBER, ISSUE_BODY, ISSUE_AUTHOR, GITHUB_TOKEN (optional: used only if an attachment needs it)

It downloads the .zip attached to the issue, takes the .bin / .xdf files out of it, files each one under
files/<manufacturer>/<family>/<OS id>/<stock|tunes|xdf>/ (or GM/Unverified/... when the family or OS id is not given),
and appends an entry for each to metadata.yaml. It changes the working tree only; the workflow commits and opens the PR.

It writes to OUT_DIR:
    ok           "true" or "false"
    title.txt    pull request title
    pr.md        pull request body
    commit.txt   commit message
    comment.md   comment for the issue (what was done, or what to fix)

Everything in the issue is untrusted: it is only ever treated as data (file bytes, and text written into YAML by a YAML library).
"""

import hashlib
import io
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

import yaml

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))  # cvn.py, from the archive checkout, is how a BIN's own OS id is read
import cvn  # noqa: E402
import segments  # noqa: E402
import vin  # noqa: E402

FILES = ROOT / "files"
METADATA = ROOT / "metadata.yaml"

FAMILIES = {"P59", "P01", "512K-PCM", "Car-LS", "Car-V6", "Duramax-LLY", "TCM"}
ALLOWED_EXT = {".bin", ".xdf"}
MAX_ZIP = 30 * 1024 * 1024        # GitHub's own attachment limit is 25 MB
MAX_FILE = 25 * 1024 * 1024
MAX_TOTAL = 100 * 1024 * 1024     # uncompressed, guards against zip bombs
MAX_FILES = 20

# Issue forms render each field as "### <label>" followed by the answer.
LABELS = {
    "Your file (zipped)": "zip",
    "What kind of file is it?": "type",
    "Vehicle": "vehicle",
    "Engine and transmission": "engine",
    "Where did the file come from?": "source",
    "Anything else": "description",
    "ECU family": "family",
    "OS id": "os_id",
    "CAL id": "cal_id",
    "Sharing": "rights",
}

ATTACHMENT = re.compile(
    r"https://github\.com/(?:user-attachments/files|[\w.-]+/[\w.-]+/files)/\d+/[^\s)\]\"'<>]+",
    re.IGNORECASE,
)


class Problem(Exception):
    """Something the contributor can fix by editing the issue."""


def parse_form(body):
    fields, current, lines = {}, None, []
    for line in (body or "").replace("\r\n", "\n").split("\n"):
        m = re.match(r"^###\s+(.+?)\s*$", line)
        if m and m.group(1) in LABELS:
            if current:
                fields[current] = "\n".join(lines).strip()
            current, lines = LABELS[m.group(1)], []
        elif current:
            lines.append(line)
    if current:
        fields[current] = "\n".join(lines).strip()
    for k, v in fields.items():
        if v == "_No response_":
            fields[k] = ""
    return fields


def one_line(text, limit=300):
    text = re.sub(r"\s+", " ", text or "").strip()
    return text[:limit]


class _NoAuthOnRedirect(urllib.request.HTTPRedirectHandler):
    """Never send the token on to another host (attachments redirect to storage)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlparse(newurl).hostname != "github.com":
            new.headers.pop("Authorization", None)
            new.unredirected_hdrs.pop("Authorization", None)
        return new


def download(url):
    token = os.environ.get("GITHUB_TOKEN", "")
    attempts = [None, token] if token else [None]
    last = None
    for tok in attempts:
        req = urllib.request.Request(url, headers={"User-Agent": "tuning-files-submission"})
        if tok:
            req.add_header("Authorization", f"Bearer {tok}")
        opener = urllib.request.build_opener(_NoAuthOnRedirect)
        try:
            with opener.open(req, timeout=60) as r:
                data = r.read(MAX_ZIP + 1)
            if len(data) > MAX_ZIP:
                raise Problem("The zip is larger than 25 MB.")
            return data
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as e:
            last = e
    raise Problem(f"The attached zip could not be downloaded ({last}). Try attaching it again.")


def unpack(data):
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise Problem("The attachment is not a valid .zip file.")
    out, total, skipped = [], 0, []
    for info in z.infolist():
        if info.is_dir():
            continue
        name = PurePosixPath(info.filename.replace("\\", "/")).name
        if not name or name.startswith(".") or "__MACOSX" in info.filename:
            continue
        if Path(name).suffix.lower() not in ALLOWED_EXT:
            skipped.append(name)
            continue
        if any(ord(c) < 32 for c in name) or len(name) > 150:
            raise Problem(f"The file name `{one_line(name, 80)}` is too long or has unusual characters. Rename it and attach the zip again.")
        if info.file_size > MAX_FILE:
            raise Problem(f"`{name}` is larger than 25 MB.")
        total += info.file_size
        if total > MAX_TOTAL or len(out) >= MAX_FILES:
            raise Problem(f"The zip holds too much: at most {MAX_FILES} files and 100 MB in one submission.")
        with z.open(info) as f:
            content = f.read(MAX_FILE + 1)
        if len(content) > MAX_FILE:
            raise Problem(f"`{name}` is larger than 25 MB.")
        if any(n == name for n, _ in out):
            raise Problem(f"The zip holds two files named `{name}`.")
        out.append((name, content))
    if not out:
        extra = f" It holds: {', '.join('`' + one_line(s, 60) + '`' for s in skipped[:5])}." if skipped else ""
        raise Problem("The zip has no .bin or .xdf file in it." + extra)
    return out, skipped


def archive_hashes():
    hashes = {}
    for p in FILES.rglob("*"):
        if p.is_file() and not any(part.startswith((".", "_")) for part in p.relative_to(FILES).parts):
            hashes[hashlib.sha256(p.read_bytes()).hexdigest()] = p.relative_to(FILES).as_posix()
    return hashes


def read_os_id(content):
    """The OS id a P01/P59 image states about itself (the OS part number in its segment table, 0x504), or "" if the image is not
    laid out like one. The same read the catalogue build uses; nothing is trusted from the file but these bytes."""
    if cvn.p01_p59_segments(content) is None:
        return ""
    os_id = str(int.from_bytes(content[0x504:0x508], "big"))
    return os_id if re.fullmatch(r"\d{7,8}", os_id) else ""


def families_of(os_id):
    """The ECU families the archive already files this OS id under (files/GM/<family>/<OS id>/...)."""
    gm = FILES / "GM"
    if not gm.is_dir():
        return set()
    return {d.parent.name for d in gm.glob(f"*/{os_id}") if d.is_dir() and d.parent.name in FAMILIES}


def place(fields, files, number, author):
    kind = fields.get("type", "")
    form_family = fields.get("family", "")
    form_os = fields.get("os_id", "").strip()
    cal_id = one_line(fields.get("cal_id", ""), 40)
    if form_os and not re.fullmatch(r"\d{7,8}", form_os):
        raise Problem(f"The OS id `{one_line(form_os, 40)}` is not a 7 or 8 digit number. Fix it or leave it blank.")

    # What the form left blank is read from the BIN itself, and the family from where the archive already keeps that OS id. What the
    # contributor typed is never overridden: if it is wrong, the BIN check fails the file for being filed under the wrong OS id.
    # A file name that carries a full VIN is renamed without it: the serial number identifies one vehicle and is never published.
    scrubbed = [(vin.scrub_name(n), c) for n, c in files]
    renamed = [(o, n) for (o, _), (n, _) in zip(files, scrubbed) if o != n]
    if len({n for n, _ in scrubbed}) != len(scrubbed):
        raise Problem("Removing the VIN from the file names would make two of them identical. Rename them and attach the zip again.")
    files = scrubbed
    ident, read_from_file = {}, {}
    for name, content in files:
        if Path(name).suffix.lower() != ".bin":
            continue
        os_id = form_os or read_os_id(content)
        family = form_family if form_family in FAMILIES else ""
        if os_id and not family:
            found = families_of(os_id)
            family = next(iter(found)) if len(found) == 1 else ""
        ident[name] = (family, os_id)
        read_from_file[name] = (not form_os and bool(os_id), form_family not in FAMILIES and bool(family))
    # A definition sent with BINs that all agree is filed with them.
    distinct = set(ident.values())
    shared = next(iter(distinct)) if len(distinct) == 1 and all(next(iter(distinct))) else None

    known = archive_hashes()
    entries, placed, filed_all, auto_notes, vin_notes = [], [], [], [], []
    vin_rules, coded_rules = vin.load_rules(), segments.load_coded_rules()
    for _, new in renamed:
        vin_notes.append(f"`{new}`: the file name carried a full VIN, so it was filed without it (the VIN inside the file is untouched).")
    for name, content in files:
        ext = Path(name).suffix.lower()
        if name in ident:
            family, os_id = ident[name]
        elif shared and not form_os and form_family not in FAMILIES:
            family, os_id = shared
        else:
            family, os_id = (form_family if form_family in FAMILIES else ""), form_os
        file_filed = bool(family and os_id)
        ecu = family if file_filed else "Unverified"
        os_dir = os_id or "unknown"
        filed_all.append(file_filed)
        got_os, got_family = read_from_file.get(name, (False, False))
        auto = [w for w, g in (("OS id", got_os), ("ECU family", got_family)) if g]
        if ext == ".xdf":
            ftype, folder = "xdf", "xdf"
        elif kind.startswith("Tuned"):
            ftype, folder = "tune", "tunes"
        else:
            ftype, folder = "stock", "stock"
        rel = f"GM/{ecu}/{os_dir}/{folder}/{name}"
        sha = hashlib.sha256(content).hexdigest()
        if sha in known:
            raise Problem(f"`{name}` is already in the archive, byte for byte, as `{known[sha]}`.")
        target = FILES / rel
        if target.exists():
            raise Problem(f"A different file named `{name}` is already at `{rel}`. Rename yours (keep it recognisable) and attach the zip again.")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        known[sha] = rel

        e = {"path": rel, "type": ftype, "manufacturer": "GM", "ecu": ecu}
        if os_id:
            e["os_id"] = os_id
        if cal_id and ftype != "xdf":
            e["cal_id"] = cal_id
        for k in ("vehicle", "engine"):
            if fields.get(k):
                e[k] = one_line(fields[k])
        e["description"] = one_line(fields.get("description", ""), 2000) or f"Submitted in issue #{number}"
        e["source"] = one_line(fields.get("source", ""))
        e["author"] = author
        note = f"Submitted by @{author} in issue #{number}."
        if auto:
            note += f" {' and '.join(auto)} read from the file, not typed in."
            auto_notes.append(f"`{name}`: {' and '.join(auto)} read from the file")
        if not file_filed:
            note += " Filed as Unverified: ECU family or OS id not given and not found in the file."
        e["notes"] = note
        if ext == ".bin":
            v = vin.check(content, e, vin_rules, segments.coded_fields(content, coded_rules) if segments.is_p01_p59(content) else None)
            facts = " ".join(str(v["says"][k]) for k in ("year", "division", "engine") if v["says"].get(k))
            if v["status"] == "mismatch":
                vin_notes.append(f"`{name}`: the VIN inside the file says {facts}, which disagrees with the entry: " + "; ".join(
                    f"{p['field']} is \"{one_line(p['entry'], 80)}\" but the VIN says {p['vin_says']}" for p in v["problems"]))
            elif v["status"] in ("match", "decoded") and facts:
                vin_notes.append(f"`{name}`: the VIN inside the file says {facts}" + ("; this agrees with the entry." if v["status"] == "match" else "."))
        entries.append(e)
        placed.append((name, rel, ftype, len(content)))
    return entries, placed, all(filed_all), auto_notes, vin_notes


def append_metadata(entries):
    text = METADATA.read_text(encoding="utf-8")
    before = len((yaml.safe_load(text) or {}).get("files", []))
    blocks = []
    for e in entries:  # one block per entry, a blank line between them, indented like the rest of the file
        dumped = yaml.safe_dump([e], sort_keys=False, allow_unicode=True, width=10000, default_flow_style=False)
        blocks.append("\n".join("  " + line for line in dumped.splitlines()))
    block = "\n\n".join(blocks)
    if not text.endswith("\n"):
        text += "\n"
    text += "\n" + block + "\n"
    after = (yaml.safe_load(text) or {}).get("files", [])
    if len(after) != before + len(entries):
        raise RuntimeError("metadata.yaml did not take the new entries as expected")
    METADATA.write_text(text, encoding="utf-8", newline="\n")


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    number = os.environ["ISSUE_NUMBER"]
    author = os.environ.get("ISSUE_AUTHOR", "unknown")
    body = os.environ.get("ISSUE_BODY", "")

    def fail(msg):
        (out / "ok").write_text("false")
        (out / "comment.md").write_text(
            f"Thanks, @{author}. This submission could not be taken yet:\n\n> {msg}\n\n"
            "Edit this issue to fix it (the **...** menu at the top of your post > **Edit**), and it will be tried again automatically.\n",
            encoding="utf-8",
        )

    try:
        fields = parse_form(body)
        if "[x]" not in fields.get("rights", "").lower():
            raise Problem("Please tick the box saying you have the right to share this file.")
        if not fields.get("source"):
            raise Problem("Please say where the file came from.")
        urls = [u for u in ATTACHMENT.findall(fields.get("zip", "")) if u.lower().rstrip("/").endswith(".zip")]
        if not urls:
            raise Problem("No .zip is attached. Zip the file, then drag the .zip into the **Your file (zipped)** box and wait for its link to appear.")
        files, skipped = [], []
        for u in dict.fromkeys(urls):
            f, s = unpack(download(u))
            files += f
            skipped += s
        entries, placed, filed, auto_notes, vin_notes = place(fields, files, number, author)
        append_metadata(entries)
    except Problem as p:
        fail(str(p))
        return

    names = ", ".join(n for n, *_ in placed)
    title = one_line(f"Add file: {names}", 120)
    rows = "\n".join(f"| `{n}` | {t} | `files/{r}` | {s:,} bytes |" for n, r, t, s in placed)
    details = "\n".join(
        f"- **{label}:** {one_line(fields.get(key, ''), 500) or '—'}"
        for label, key in (("Kind", "type"), ("Vehicle", "vehicle"), ("Engine and transmission", "engine"),
                           ("Source", "source"), ("ECU family", "family"), ("OS id", "os_id"), ("CAL id", "cal_id"))
    )
    note = (
        "" if filed else
        "\n> [!NOTE]\n> The ECU family or OS id was not given and could not be read from the file, so at least one file is under `GM/Unverified/` and the BIN check skips it. "
        "That is fine to merge. To file it properly instead, ask the contributor to fill in both and edit the issue, and this pull request updates itself.\n"
    )
    auto_note = ("\nRead from the file itself (the form left it blank): " + "; ".join(auto_notes) + ".\n") if auto_notes else ""
    vin_note = ("\n**VIN check** (what the VIN inside each BIN says; the VIN itself is not published):\n" + "\n".join("- " + n for n in vin_notes) + "\n") if vin_notes else ""
    skipped_note = f"\nIgnored in the zip (not .bin or .xdf): {', '.join('`' + one_line(s, 60) + '`' for s in skipped[:10])}\n" if skipped else ""
    pr = f"""Submitted by @{author} in #{number}. Merging this publishes the file(s) and closes the issue.

| file | type | goes to | size |
|---|---|---|---|
{rows}

{details}

**Anything else:** {one_line(fields.get('description', ''), 2000) or '—'}
{auto_note}{vin_note}{note}{skipped_note}
**To review:** wait for the **Check BIN files** result below, read the entry added to `metadata.yaml`, then merge (or close with a comment).\nA BIN that passes the check gets its `file_check: valid` entry added to this pull request automatically.
You can edit `metadata.yaml` in this pull request on the website before merging.

Closes #{number}
"""
    (out / "ok").write_text("true")
    (out / "title.txt").write_text(title, encoding="utf-8")
    (out / "pr.md").write_text(pr, encoding="utf-8")
    (out / "commit.txt").write_text(f"{title}\n\nSubmitted in issue #{number}.\n", encoding="utf-8")
    where = "in its folder" if filed else "under *Unverified* (no ECU family or OS id was given)"
    (out / "comment.md").write_text(
        f"Thanks, @{author}! Your file was taken in and filed {where}. It is now waiting for the automatic check and a maintainer's review: "
        "PR_URL\n\nIf something is wrong, edit this issue and the pull request updates itself.\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
