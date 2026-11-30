# Adding a file to the archive

You can do this on the GitHub website with a free account. You don't need to install anything, know git, or work out where the file goes:
you upload it to one folder, say what it is, and the maintainer files it.

**Only add files you have the right to share**, and say honestly where the file came from. Calibration files belong to their manufacturers
and are shared here for personal and educational use.

## Add a file (about two minutes)

1. **Upload it.** Open the [`files/_inbox`](files/_inbox) folder and click **Add file > Upload files**. Drag in your BIN or XDF and keep the
   name it has. At the bottom of the page click the green **Propose changes** button. (If you have write access to the repository, first
   choose **Create a new branch for this commit and start a pull request**, then click the button.)
2. **Say what it is.** GitHub shows a page called *Comparing changes*. Click **Create pull request**. In the box that opens, fill in the short
   form: the vehicle, engine, years, transmission, and where the file came from (for example "my own read with PCM Hammer"). Then click
   **Create pull request** again.
3. **Wait for the check.** A check runs on your file within a few minutes and shows a green tick or a red cross at the bottom of the pull
   request. (On your first pull request it may wait until the maintainer lets it run.) If it fails, the maintainer will tell you why in
   the pull request.

That's all. The maintainer reviews the file, moves it into its proper folder, writes its catalogue entry, and it appears on the site.

Files in `_inbox` are never shown on the site or offered for download until the maintainer has filed them. The website accepts files up to
25 MB.

## What the check does

It runs PCM Hammer's own file validator on every BIN in the pull request and:
- fails it if PCM Hammer does not recognise it or a checksum is wrong,
- fails it if it is filed under an OS id that is not the one inside it,
- fails a tune whose operating-system code differs from stock (a doctored file can have correct checksums),
- asks the maintainer to look when there is nothing to compare it with.

A pass means a sound image. It does not mean the file has been tried on a car, and the site says so.

## After you have used a file

Use the **I used this file** link next to the file on the site. It is a short form, not a pull request.

---

## Filing a file yourself (optional, for experienced contributors)

If you know git and know the OS id inside your BIN, you can file it in its final place and write its entry yourself. This saves the
maintainer a step; it is never required.

Fork the repository, add the file and its `metadata.yaml` entry on a branch, push, and open a pull request. You do not need to run
`build_catalog.py` or touch `catalog/`: the site rebuilds itself after a merge.

### Where it goes

```
files/Manufacturer/ECU-family/OS-id/stock/     factory calibrations
files/Manufacturer/ECU-family/OS-id/tunes/     tuned BINs
files/Manufacturer/ECU-family/OS-id/xdf/       definitions
```

For example `files/GM/P59/12587603/stock/MyTruck.bin`. **File it under the OS id that is inside the BIN**, not the one in the file name: the
check fails a BIN filed under the wrong OS id. If you are not sure what the file is, use `_inbox` instead. Keep the file's original name.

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

Do **not** add `file_check`, `verified` or `reports`. The maintainer sets those. For a tune, say in the description which stock BIN it is
based on: the check compares a tune with the stock files of the same OS already in the archive.

---

## For the maintainer: filing an inbox submission

1. **Review the pull request.** Read the check result and the description. If the file is sound and the description is enough to identify it,
   merge it. (Files in `_inbox` are not published, so merging does not put it on the site.) If not, ask in the pull request or close it.
2. **File it.** On your machine:
   ```
   git checkout master && git pull
   git checkout -b file-SHORTNAME
   git mv "files/_inbox/NAME.bin" "files/GM/P59/OSID/stock/NAME.bin"
   ```
   Use the OS id inside the BIN (PCM Hammer or TunerPro shows it), not the one in the file name. Add the file's entry to `metadata.yaml`, using what the contributor
   wrote in the pull request, then commit, push, and open a pull request.
3. **Merge that one.** The check runs again, this time also confirming the file sits under the right OS id. After the merge the site
   rebuilds and the file is published.
