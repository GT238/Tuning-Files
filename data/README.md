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

- `snapshot-2026-11`: imported once from the `XML/Reference-CVN.xml` list shipped with
  [Universal Patcher](https://github.com/joukoy/UniversalPatcher) by joukoy and contributors (commit `de421df`, 29 October 2026).
  The archive does not download anything from that project; this file is the archive's own copy.
- Values the archive confirms or adds itself go in as new rows with their own `source`, for example `read-<name>-<date>` for a CVN
  read from a PCM by a named contributor. Keep one row per part number and source; if two sources disagree, keep both rows and
  raise it with the maintainers.

### Evidence grades

The `source` column says how strong the evidence for a row is, and the checks treat the grades differently:

| source starts with | meaning | effect |
|---|---|---|
| `snapshot-` | GM's list, as imported | a segment that differs is **modified**; a stock file with a modified segment fails CI |
| `read-` | a CVN read from a PCM that was never reprogrammed, by OBD-II Mode 9 PID 04, with the BIN read from the same PCM calculating to the same value | same as `snapshot-` |
| `candidate-` | the same CVN calculated from several **independent** BINs believed to be stock (different vehicles or contributors, not copies of one forum file), for a part number GM's list lacks | shown as "≈ candidate CVN"; never fails a file and never counts as a match |

A candidate becomes a `read-` row when someone confirms it from a car. Keep the evidence in the source, for example
`candidate-3-independent-bins-2026-12`. A candidate can only be added for a part number that has no `snapshot-` or `read-` row.
`python cvn.py --validate` checks the file (CI runs it).

To add or correct a value, edit this file in a pull request and say where the value came from.

**Byte order.** For some older P01 part numbers (1999-2000 calibrations, for example 9358673) the snapshot holds the CVN with its two
bytes the other way round: a stock file then misses on every calibration segment by exactly a byte swap. The values are kept as
imported; `cvn.py` counts a byte-swapped match as a match and marks it as such.

### License

Universal Patcher is licensed under the GNU General Public License, version 3, so the `snapshot-2026-11` rows are too. The full
license text is in [`LICENSE-GPL-3.0.txt`](LICENSE-GPL-3.0.txt). This file as a whole is distributed under the same license.

**Changes from the original** (made 30 November 2026, as the GPL asks modified copies to say): converted from XML to CSV; leading
zeros removed from each CVN (keeping at least four hex digits); rows sorted by part number; the `source` column added. No part
number or CVN value was changed.

This license covers this data file only. `cvn.py`, which reads it, was written for this archive and does not contain Universal
Patcher code.
