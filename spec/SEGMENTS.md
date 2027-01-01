# Segments and golden vectors (DRAFT for review)

Status: draft. Nothing here is implemented yet. It is the contract between the catalogue (this repo), PcmTuner and any other tool
that uses the archive.

## 1. The model

A **segment** is one part of a P01/P59 image: the operating system, a calibration, a diagnostic block and so on. The catalogue does
not take segments as uploads. It **derives them from each BIN** when the BIN is added, so a segment can never disagree with its
parent file, and the metadata the BIN already carries (OS, engine, transmission, years, source) is inherited.

- The BIN is the only source of truth. Segment entries point *into* it (parent path, sha256, range). No second copy is stored.
- The same bytes seen in several BINs are **one segment**, identified by the sha256 of its bytes, with a `seen_in` list.
- The default pool offered to users is **stock segments only**. Segments from a `tune` parent are marked `modified: true` and
  are shown only when the user asks for them.
- **The identity block (0x4000-0x7FFF: VIN, seed/key, hardware number, serial, calibration ID) is never a segment.** It is not in
  the segment table, so segments carry no identity data. Published BINs keep their VIN as they were found: it is evidence that the
  file is a read from a real car (all 20 P01/P59 BINs in the archive hold exactly one check-digit-valid VIN, the other slot blank).
  It does not prove the calibration is stock, because a tune keeps its VIN. Files PcmForge *builds* are different: they never
  carry a donor's VIN.

## 2. Boundaries (the one convention)

- `start` and `end` are absolute image offsets, **inclusive**, and `start` is **the checksum word** (the first byte of the
  segment). This is the convention of Universal Patcher's `P01-P59.xml`, the catalogue's `cvn.py` and PcmForge.
- PcmTuner's reader starts each calibration segment 2 bytes later, just after the checksum word. That is an internal detail: when
  PcmTuner reads or writes catalogue data it converts (`start = checksum_address`).
- The **OS** segment is two ranges joined: `0x0000-0x3FFF` and `0x20000-<OS end>`. It is listed as `ranges`, not one span.
- A segment is placed into a target only if the target's segment table has a segment of the same name with the **same start, end
  and length**.

## 3. Segment kinds

`OS, EngineCal, EngineDiag, TransCal, TransDiag, Fuel, System, Speedometer` (the names of the segment table, in table order).

| kind | engine | transmission |
|---|---|---|
| EngineCal, EngineDiag | **required** | - |
| TransCal, TransDiag | - | **required** |
| OS, Fuel, System, Speedometer | - | - |

"Required" means the parent entry's `engine` / `transmission` field must be set, or ingest flags the segment `needs_metadata`
and keeps it out of the default pool. A BIN's name and its vehicle cannot say whether it is a 6.0L or a 4L80E, so the catalogue never guesses from them. It does read what the
calibration itself states (section 9).

`Eeprom_data` (found by search, not by the table) is **out of scope** for the first version. See open questions.

## 4. Segment entry (in `catalog/index.json`, under `segments`)

```json
{
  "id": "sha256 of the segment's bytes (canonical ranges)",
  "kind": "EngineCal",
  "part_number": "00C0138E",
  "part_number_decimal": "12587918",
  "cvn": "7009",
  "gm_record": "match | modified | unknown",
  "gm_record_swapped": false,
  "length": 58064,
  "family": "P59",
  "engine": "5.7L LS1 V8",
  "transmission": null,
  "modified": false,
  "needs_metadata": false,
  "seen_in": [
    {"os_id": "12587603", "path": "GM/Car-LS/12587603/stock/...", "sha256": "<parent sha256>",
     "ranges": [[32768, 90831]], "image_size": 1048576}
  ]
}
```

- **Placement belongs to the sighting.** `ranges` and `image_size` are per `seen_in` item, not per segment: the same bytes can sit at
  different addresses under different OS ids (7 of the first 211 segments do: the same Fuel or TransDiag block, shifted by 16 bytes,
  under OS 12585950 and 12587603). Earlier drafts kept one `ranges` on the entry, taken from whichever BIN came first, which is wrong
  for every other sighting. Within one OS id the placement is the same in every BIN (the segment table is part of the OS segment); the
  build warns if it is not, which would mean a BIN with a changed segment table.

- `part_number` is an 8-digit hex string; `part_number_decimal` is the number as GM and the XDFs write it. `cvn` is 4 hex digits, as stored.
- `gm_record` uses the three verdicts `cvn.py` already produces. `gm_record_swapped` is true when GM's list has the two bytes the
  other way round (a match, and said so).
- `family` and `image_size` come from the parent. P01 and P59 are different families even at the same size.

### Compatibility (what PcmTuner filters by)

A catalogue segment is **offered for a target BIN** when all of these hold:

1. same `kind`, and the same `ranges` and `length` as the target's segment of that kind, **taken from the sighting under the target's
   OS id** (a segment seen under several OS ids has one placement per sighting, and they may differ);
2. same `image_size` (from that sighting) and `family`;
3. the target's OS id is in the segment's `seen_in` list (**same-OS, the safe default**).

A segment that passes 1 and 2 but not 3 is shown in a separate "different OS" group with the warning PcmTuner already gives
(`SegmentSwapGuard`). Engine and transmission are shown for every EngineCal/TransCal so the person can see what they are picking.

## 5. Ingest checks (catalogue build)

Each BIN added to the archive is checked. **error** blocks the entry; **flag** keeps it and marks it.

| check | result |
|---|---|
| size is 512 KiB or 1 MiB for a P01/P59 entry | error |
| header OS id (0x504, 0x502 == `00 01`) equals the entry's `os_id` | error on mismatch |
| segment table readable | error |
| each segment's stored checksum equals the computed one | flag `checksum_bad` (a tune may differ on purpose) |
| each segment's CVN against GM's record | recorded as `gm_record`; a `stock/` entry with `modified` is an error |
| the identity block (0x4000-0x7FFF): one of the two VIN slots (0x4021, 0x6021) holds a VIN whose check digit is valid | informational, recorded as `identity` (`vin_valid`, `vin_missing`, `blank`, `filler`); never an error. Published BINs keep their VIN. |
| sha256 already in the archive | error (duplicate) |
| an EngineCal/TransCal segment whose parent lacks engine/transmission | flag `needs_metadata` |

`verified: true` is **not** set by these checks. It still means "matched against a known-good copy".

## 6. Golden vectors

A vector is the correct answer for one real file. Every implementation (this repo's `cvn.py`, PcmTuner's C#, PcmForge while it
exists) must produce exactly the vector's answer for that file. This is how the three stay in step.

- **No bytes in the vector.** It names the file by `sha256` and holds only expected values. A test finds the BIN locally by its
  sha256 and **skips** (visibly) if it does not have it. Vectors can therefore be public without publishing a file.
- Format: schema 2, in `spec/vectors/` and made by `spec/vectors.py`. It carries what PcmForge's schema 1 did (`sha256`, `size`,
  `os_id`, per segment `name`, `part_number`, `stored_checksum`, `cvn`, `verdict`) with `ranges` in place of `start`/`end`.

```json
{
  "schema": 2,
  "sha256": "...", "size": 1048576, "family": "P59",
  "os_id": 12587603,
  "segment_convention": "start/end inclusive; start is the checksum word",
  "identity_block": "blank | filler | vin_valid | vin_invalid",
  "segments": [
    {"name": "EngineCal", "ranges": [[32768, 90831]], "part_number": "00C0138E", "version": "AD",
     "stored_checksum": 49422, "computed_checksum": 49422, "checksum_ok": true,
     "cvn": "7009", "verdict": "match", "verdict_swapped": false, "id": "<sha256 of the segment's bytes>"}
  ]
}
```

- `identity_block` is a class, never the VIN.
- `id` lets a test prove that two tools slice the same bytes, not just agree on numbers.
- Vectors are generated from the reference implementation and then **reviewed by a person**; they are not regenerated silently.
  A change to a vector is a visible diff.
- A negative set is required: a truncated file, a wrong-size file, a non-P01/P59 image, a file with a bad header. Expected result:
  refused, with a stated reason.

## 7. Who does what

| piece | repo |
|---|---|
| this spec, the vectors, the ingest checks, segment derivation, `cvn.py` conformance | catalogue |
| conformance tests (C#), reading `index.json`, the compatible-segment list in the swap dialog, the cache | PcmTuner |
| supplying data and vector inputs, then retiring | PcmForge |

## 8. Open questions

1. **Eeprom_data**: include it later, or leave it out for good?
2. **Part number to engine/transmission map**: not needed. The same part number always means the same bytes, so a segment already inherits
   its label from any BIN that carries those bytes, and labels the catalogue lacks are read from the calibration (section 9).
3. **Segment files**: the library (section 10) names a file per segment (`segments/<sha256>.bin`) and says whether it is `available`.
   The build writes them by default (they are the same bytes as the parts of the published BINs, each checked against its id), and
   `--no-segment-files` turns that off. Whether to keep them published is the maintainer's decision; the format does not depend on it.
4. **Non-P01/P59 families** (E38, E67, P10, Saab): this draft is P01/P59 only. The model carries over; the table reader does not.
5. **Sidecar**: PcmTuner's `*.segment.json` should be this schema's entry (minus `seen_in`) so a user's own segment can be
   contributed unchanged. It currently uses `SourceOffset` (after the checksum word) and its own field names.

## 9. Labels read from the calibration

A P01/P59 calibration holds coded bytes for its own engine and transmission (the XDFs call them "Engine Type" and "Transmission Type").
`spec/coded_fields.json` lists, per OS, where they are and what each value means.

- **Offsets are from the start of the segment** (its checksum word), never absolute. Each OS puts its segments at slightly different
  addresses, so a fixed image address is right for one OS and silently wrong for the others (the 2005 CTS-V manual would read "4L60E").
- A label read this way fills only a field nobody entered, and is marked `engine_from` / `transmission_from` = `calibration`. A label a
  person entered always outranks it.
- **A rule enters the file only after it agrees with every labelled BIN of its OSes.** The build re-checks that on every run: an entry that
  disagrees with its own calibration is listed in `checks.coded_field_disagreements`, and CI fails on it. Neither side is overwritten.
- The value 0 of the transmission byte is "4L60E" in the XDF and may also cover the 4L65E, which the byte does not separate.
- A new OS gets no labels until a rule is added for it. A rule for a new OS is found by comparing its BINs that already have stated labels.
- The golden vectors carry `coded_fields` (what the calibration states) so every tool can check its reading.

## 10. The segment library (what an assembling tool reads)

Status: draft, format version 1. It is a **published view of the segments above**, made by `library.py` from `catalog/index.json`. `build_catalog.py` runs it on every build and the site publishes it at `catalog/library/`, beside the catalogue's `index.json` (so a tool finds it at `library/` relative to the index's address). `--no-segment-files` publishes the manifests without the segment files; each option then says `available: false`. The build fails if the library is inconsistent (a file that does not hash to its name, an `available` flag that disagrees with the files, a composition naming an unlisted segment). It
adds nothing the catalogue does not already know; it is shaped for a tool that builds a BIN (PcmTuner's wizard) rather than for
searching. The example is `spec/examples/library-os-12587603.json`.

### Layout

```
library/
  index.json            the OSes in the library, their rating and the manifest for each
  os/<os id>.json       one manifest per OS
  segments/<sha256>.bin the bytes of each stock segment (optional, see section 8 question 3)
```

`index.json`: `format`, `format_version`, `generated`, and `os`, a list of `{os_id, families, rating, offered, stock_reads, manifest}`.

### Manifest for one OS

| field | meaning |
|---|---|
| `format`, `format_version` | `"tuning-files-segment-library"` and `1`. A tool that sees a higher version must say so and not guess. |
| `os_id`, `families`, `image_size` | as in section 4. `families` lists every `family` value the OS's segments carry (the catalogue's ECU folder names, so it can hold `Car-LS` and `P59` together). |
| `rating`, `offered` | the seeding rating (`well seeded`, `partly seeded`, `thin`, `no segments (not a P01/P59)`), and whether the wizard should offer this OS: true for `well seeded` and `partly seeded` only. |
| `stock_reads`, `donors`, `coverage` | how many stock BINs the list is drawn from, how many different authors gave them, and the Good-Turing coverage for EngineCal and TransCal. Shown so the person can judge how complete the list is. |
| `kinds` | per segment kind: `choice` (true for EngineCal and TransCal: what a person picks), `ranges` (where the segment sits in this OS's image, inclusive, start is the checksum word: section 2), and `options`. |
| `outside_segments` | the byte ranges of the image that no segment covers. They are not in the library; the assembling tool takes them from the customer's own read of their PCM (this is where the VIN and the car's unique data sit: section 1). |
| `stock_compositions` | every way the stock reads of this OS were actually put together: `{reads, segments: {kind: segment id}}`. Segment ids only: no path, author or VIN. |

An **option** is `{id, part_number, part_number_hex, cvn, gm_record, length, reads, file, available}` and, for an EngineCal or
TransCal, a `label` (the engine or transmission). `id` is the segment's sha256 (section 4); `reads` is how many stock BINs of this OS
contain exactly those bytes; `file` is `segments/<id>.bin`; `available` is whether that file is published.

Only stock segments (`modified: false`) appear. A segment that is in no stock read of the OS does not appear under it.

### What a tool may and may not assume

- **OS and the two choices do not decide everything.** Within the OS's stock reads, EngineDiag, TransDiag, Fuel, System and Speedometer do
  *not* each follow from the engine calibration (for OS 12587603: 14 engine calibrations, 11 to 14 variants of each of the others, and 15
  to 18 (engine, kind) pairs actually seen). The tool must offer those kinds too. `stock_compositions` is the evidence for a default:
  the companions that were seen with the chosen calibration. Any combination not in `stock_compositions` is a guess, and the tool says so.
- A segment is only placed where `ranges` says (section 2, compatibility rule 1). The manifest is per OS, so that holds by construction.
- The tool still runs its own validation (checksums, CVN against GM's record) on the assembled image before it is offered for writing.
  The library's `gm_record` says the segment was right when it was archived, not that a combination works in a car.
- `offered: false` is a recommendation; a tool may still show the OS with a warning.

