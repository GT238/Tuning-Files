# Adding a file to the archive

All you need is a free GitHub account. You don't need to install anything, know git, or work out where the file goes. Downloading
from the site needs no account at all.

**Only add files you have the right to share**, and say honestly where the file came from. Calibration files belong to their manufacturers
and are shared here for personal and educational use.

What you write about a file (the vehicle, where it came from, your notes) is shared under
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/), and code you contribute under the GPL v3 or later, so the community
can always keep the archive going. The file itself stays its owner's. Details: [LICENSES.md](LICENSES.md).

## Add a file (about two minutes)

1. **Zip it.** GitHub only accepts .zip attachments. On Windows, right-click the file > **Compress to ZIP file** (or **Send to > Compressed
   (zipped) folder**). Several files can go in one zip if the same details apply to all of them.
2. **Fill in the form.** Open the [**Add a file** form](https://github.com/GT238/Tuning-Files/issues/new?template=add-a-file.yml) (sign in
   if asked). Drag your .zip into the first box and wait for its link to appear, then fill in what you know: the vehicle, the engine, and
   where the file came from. If you know the ECU family and the OS id inside the BIN, fill those in too; if not, leave them blank. Click
   **Create**.
3. **That's it.** Within a minute or two a comment on your post links to the pull request made from it. The file is checked automatically,
   and a maintainer reviews it and adds it to the site. If the comment says something needs fixing, edit your post (the **...** menu >
   **Edit**) and it is tried again.

Files must be 25 MB or smaller (GitHub's limit for attachments).

## What happens to your file

A workflow takes the file out of your zip, files it in the archive under its ECU family and OS id, writes its catalogue entry from what you
filled in, and opens a pull request. If you left the OS id blank, it is read from the BIN itself, and the ECU family is taken from where the
archive already keeps that OS id. Only when neither works is the file filed under *Unverified*, where a maintainer can move it later.

The check then runs PCM Hammer's own file validator on every BIN and:
- fails it if PCM Hammer does not recognise it or a checksum is wrong,
- fails it if it is filed under an OS id that is not the one inside it,
- fails a tune whose operating-system code differs from stock (a doctored file can have correct checksums),
- asks the maintainer to look when there is nothing to compare a tune with.

A BIN filed under `stock/` is judged on its own (a recognised image of the right OS, correct checksums) and is not compared with other
stock files, because another vehicle's calibration differs from them by design. Whether it really is GM's calibration is the CVN check below.

It also checks each P01/P59 BIN against GM's **CVN** records. Every calibration segment (engine, transmission, fuel, ...) carries its
GM part number, and GM gave each part number a CVN, a fingerprint of the segment's exact contents. If a BIN filed as **stock** has a
segment whose fingerprint differs from GM's, it has been changed, and the check fails: submit it as a tune instead. The fingerprints
are in [`data/gm-cvn-reference.csv`](data/gm-cvn-reference.csv).

A pass means a sound image. It does not mean the file has been tried on a car, and the site says so. A BIN that passes gets the green
**file check: valid** badge automatically: the check adds `file_check: valid` to the pull request's `metadata.yaml`. Files under *Unverified*
are not checked, so they get no badge.

## After you have used a file

Use the **I used this file** link next to the file on the site. It is a short form, like the one above.

---

## With git (optional, for experienced contributors)

Fork the repository, add the file and its `metadata.yaml` entry on a branch, push, and open a pull request. You do not need to run
`build_catalog.py` or touch `catalog/`: the site rebuilds itself after a merge.

### Where it goes

```
files/Manufacturer/ECU-family/OS-id/stock/     factory calibrations
files/Manufacturer/ECU-family/OS-id/tunes/     tuned BINs
files/Manufacturer/ECU-family/OS-id/xdf/       definitions
```

For example `files/GM/P59/12587603/stock/MyTruck.bin`. **File it under the OS id that is inside the BIN**, not the one in the file name: the
check fails a BIN filed under the wrong OS id. If you are not sure, use `files/GM/Unverified/unknown/stock/`. Keep the file's original name.

### The entry

Add one block to the end of `metadata.yaml`. `path` is the file's location under `files/`, with forward slashes:

```yaml
  - path: "GM/P59/12587603/stock/MyTruck.bin"
    type: stock                 # stock | tune | xdf | tool | doc | other
    manufacturer: GM
    ecu: P59
    module: PCM
    os_id: "12587603"
    cal_id: "12589999"          # if you know it
    vehicle: "2004 Chevrolet Silverado 1500"
    engine: "5.3L LM7"
    years: "2004"
    description: "Stock read from my own truck"
    source: "My own read, PCM Hammer 1.x"
```

Do **not** add `file_check`, `verified` or `reports`. `file_check` is added automatically when a pull request from the submission form passes the check; the maintainer sets the others. For a tune, say in the description which stock BIN it is
based on: the check compares a tune with the stock files of the same OS already in the archive.

---

## For maintainers

**Reviewing a submission.** Each form submission arrives as a pull request named *Add file: ...*, made by the **Take a submission**
workflow. Wait for the **Check BIN files** result, read the entry it added to `metadata.yaml` (you can edit it in the pull request on the
website), and merge it like any pull request. Merging publishes the file and closes the contributor's issue. To decline, close the pull
request and the issue with a comment.

If the check does not appear on the pull request, start it by hand: **Actions > Check BIN files > Run workflow**, and pick the
`submission/issue-...` branch.

**Moving an Unverified file** once you know what it is: on your machine, `git mv` it to its proper folder, update its `path`, `ecu` and
`os_id` in `metadata.yaml`, and open a pull request. The check runs on the moved file.

**One-time settings** (repository owner):
- Settings > Actions > General > Workflow permissions: tick **Allow GitHub Actions to create and approve pull requests**. Without it,
  submissions cannot become pull requests.
- To let someone else review and merge: Settings > Collaborators > **Add people**, with the *Write* role (or *Maintain*).
