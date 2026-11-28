# Adding a file to the archive

Files come in through a **pull request**. A check runs on every pull request and tells you, and the maintainer, whether the BIN is a sound
image of the operating system it is filed under. The maintainer reads the result and merges or declines. You do not need to install anything:
you can do all of it on the GitHub website with a free account.

**Only add files you have the right to share**, and keep the `source` honest. Calibration files belong to their manufacturers and are
shared here for personal and educational use.

## On the GitHub website (no git needed)

1. Open the [`files`](files) folder and go to the right place (see **Where it goes** below). Click **Add file > Upload files** and drop in
   your BIN, keeping its original name. GitHub offers to make a copy (a fork) for you. Name the change "Add <file name>" and choose
   **Create a new branch and start a pull request**. (The website takes files up to 25 MB.)
2. In your copy, open `metadata.yaml`, click the pencil, and add an entry for the file at the end (see **The entry** below). Save it to the
   same branch.
3. Open the pull request. Fill in the checklist it shows. Wait for the **check** to finish (the first pull request from a new contributor
   may wait for the maintainer to approve the run).

## With git

Fork, clone, add the file and the `metadata.yaml` entry on a branch, push and open a pull request. Nothing else is needed. You do not need
to run `build_catalog.py` or touch `catalog/`: the site rebuilds itself after the maintainer merges.

## Where it goes

```
files/<Manufacturer>/<ECU family>/<OS id>/stock/     factory calibrations
files/<Manufacturer>/<ECU family>/<OS id>/tunes/     tuned BINs
files/<Manufacturer>/<ECU family>/<OS id>/xdf/       definitions
```

For example `files/GM/P59/12587603/stock/MyTruck.bin`. **File it under the OS id that is inside the BIN**, not the one in the file name: the
check fails a BIN filed under the wrong OS id. If you are not sure what the file is, put it under `GM/Unverified/` and say so.
Do not rename files to make them look tidier; keep the name you got (provenance).

## The entry

Add one block to `metadata.yaml`. `path` is the file's location under `files/`, with forward slashes:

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

Do **not** add `file_check`, `verified` or `reports`. The maintainer sets those.

For a tune, say what it is based on (the stock BIN it came from) in the description. The check compares a tune with the stock files of
the same OS already in the archive, and it fails a tune whose operating-system code has been changed.

## What the check does

It builds PCM Hammer's own validator and, for every BIN your pull request adds or changes:
- fails it if PCM Hammer does not recognise it or a checksum is wrong,
- fails it if it is filed under an OS id that is not the one inside it,
- fails a tune whose OS code differs from stock (a doctored file can have correct checksums),
- asks the maintainer to look when there is nothing to compare with.

A pass means a sound image. It does not mean the file has been tried on a car, and the site says so.

## After you have used a file

Use the **I used this file** link next to the file on the site. It is an issue form, not a pull request.
