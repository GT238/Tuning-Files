#!/usr/bin/env python3
"""
Record the BINs that passed the BIN check in metadata.yaml as `file_check: valid` with today's date.

    python record-checks.py RESULTS_FILE

RESULTS_FILE has one line per BIN that passed (its path under files/), written by check-bins.sh. Only entries that have no
`file_check` yet are touched, so running it twice changes nothing the second time. Prints the paths it recorded, one per line,
and nothing if there was nothing to do. Edits the text of metadata.yaml in place (two lines inserted under the entry's `type:`),
so the rest of the file, its comments and its layout, stay exactly as they were.

The paths are data: they are only compared with the `path:` values already in metadata.yaml, never run or used to open a file.
"""

import datetime
import sys
from pathlib import Path

import yaml

METADATA = Path.cwd() / "metadata.yaml"


def main():
    passed = {line.strip() for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if line.strip()}
    if not passed:
        return
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    lines = METADATA.read_text(encoding="utf-8").split("\n")

    # entry boundaries: each entry starts at a "  - path:" line and runs to the next one
    starts = [i for i, l in enumerate(lines) if l.startswith("  - path:")]
    recorded, inserts = [], []
    for n, start in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(lines)
        path = yaml.safe_load(lines[start][len("  - path:"):])
        block = lines[start:end]
        if path not in passed or any(l.startswith("    file_check:") for l in block):
            continue
        type_line = next((start + k for k, l in enumerate(block) if l.startswith("    type:")), None)
        if type_line is None or lines[type_line].split(":", 1)[1].strip() not in ("stock", "tune"):
            continue
        inserts.append((type_line + 1, [f"    file_check: valid", f'    file_check_date: "{today}"']))
        recorded.append(path)

    for at, new in sorted(inserts, reverse=True):
        lines[at:at] = new
    if not recorded:
        return
    text = "\n".join(lines)
    after = yaml.safe_load(text).get("files", [])
    got = {e["path"] for e in after if e.get("file_check") == "valid" and e.get("file_check_date") == today}
    if not set(recorded) <= got:
        raise RuntimeError("metadata.yaml did not take the file_check entries as expected")
    METADATA.write_text(text, encoding="utf-8", newline="\n")
    print("\n".join(recorded))


if __name__ == "__main__":
    main()
