# Reference data

## gm-cvn-reference.csv

The CVN (Calibration Verification Number) GM assigned to each calibration segment, by the segment's part number. `cvn.py` works
out the CVN of every segment in an archived BIN and compares it with this list. A match means the segment is byte for byte what GM
released; a mismatch means it has been changed.

Columns:

| column | meaning |
|---|---|
| `part_number` | the segment's GM part number, as stored in the segment's header |
| `cvn` | the expected CVN, in hex (for P01/P59 segments: the CRC-16 of the segment, as GM writes it) |
| `source` | where the value came from (see below) |

Sources:

- `snapshot-2026-11`: imported once, in November 2026, from the `Reference-CVN.xml` list shipped with
  [Universal Patcher](https://github.com/joukoy/UniversalPatcher) by joukoy (commit `de421df`, 29 October 2026). That project is
  licensed under the GNU GPL v3, and so are these rows. The archive does not download anything from that project; this file is
  the archive's own copy.
- Values the archive confirms or adds itself go in as new rows with their own `source`, for example `read-<name>-<date>` for a CVN
  read from a PCM by a named contributor. Keep one row per part number and source; if two sources disagree, keep both rows and
  raise it with the maintainers.

To add or correct a value, edit this file in a pull request and say where the value came from.
