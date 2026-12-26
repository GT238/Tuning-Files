#!/usr/bin/env bash
# Checks every BIN a pull request adds, changes or moves under files/, with tunecheck.
#
#   check-bins.sh <base commit> <path to tunecheck.dll>
#
# Fails (exit 1) if any BIN fails its check. A BIN that only "needs review" does not fail the run: it is listed in the summary
# for a maintainer to look at. BINs under Unverified/ are not checked (that folder is for files nobody has identified yet).
#
# tunecheck is built from the PcmSuite project; see .github/workflows/check-files.yml.

set -u

BASE="$1"
TUNECHECK="$2"
# If set, the path of a file that gets one line (the path under files/) for every BIN that PASSED. record-checks.py reads it.
RESULTS="${CHECK_RESULTS:-}"
[ -z "$RESULTS" ] || : > "$RESULTS"
SUMMARY="${GITHUB_STEP_SUMMARY:-/dev/stdout}"
WORK="$(mktemp -d)"

# The checker looks for a definition in ONE folder; the archive keeps them in a folder per OS, so gather them.
mkdir -p "$WORK/xdfs"
find files -iname '*.xdf' -print0 | while IFS= read -r -d '' x; do cp -n "$x" "$WORK/xdfs/" 2>/dev/null; done

# What a tune is compared with: the stock files of the archive AS IT WAS BEFORE this pull request, and only those in stock/ folders.
# Using the base commit means a pull request cannot vouch for itself by adding a doctored "stock" file next to its tune; using stock/
# only means a tune is never measured against another tune.
mkdir -p "$WORK/base" "$WORK/stock"
git archive "$BASE" files 2>/dev/null | tar -x -C "$WORK/base" 2>/dev/null || true
n=0
if [ -d "$WORK/base/files" ]; then
  while IFS= read -r -d '' s; do
    n=$((n + 1))
    mkdir -p "$WORK/stock/$n"
    cp "$s" "$WORK/stock/$n/"
  done < <(find "$WORK/base/files" -ipath '*/stock/*' -iname '*.bin' -print0)
fi
echo "Using $n stock file(s) from before this pull request as the reference."

passed=0
review=0
failed=0
skipped=0
rows=""
details=""

while IFS= read -r -d '' f; do
  case "${f,,}" in
    *.bin) ;;
    *) continue ;;
  esac

  case "$f" in
    */Unverified/*)
      skipped=$((skipped + 1))
      rows+="| \`$f\` | skipped (Unverified) |"$'\n'
      continue
      ;;
  esac

  # files/<manufacturer>/<family>/<OS id>/<stock|tunes>/<name>.bin : a numeric folder is the OS id the BIN is filed under.
  osdir="$(basename "$(dirname "$(dirname "$f")")")"
  expect=()
  if [[ "$osdir" =~ ^[0-9]{7,8}$ ]]; then
    expect=(--expect-os "$osdir")
  fi

  case "$f" in
    */stock/*)
      # A factory calibration is judged on its own: a recognised image of the OS it is filed under, with correct checksums. It is NOT
      # compared with the archive's other stock files (another vehicle's calibration differs from them by design, and the checker would
      # send every one of them to a person). That the calibration really is GM's is the separate CVN step in check-files.yml, which
      # fails a stock BIN that has been changed. Only the checker's "no stock file to compare with" warning is let through here; any
      # other warning, or any failure, keeps the file at REVIEW or FAIL.
      out="$(dotnet "$TUNECHECK" "$f" --xdf-dir "$WORK/xdfs" "${expect[@]}" 2>&1)"
      code=$?
      if [ "$code" -eq 1 ] \
         && grep -q 'all checksums are valid' <<<"$out" \
         && [ "$(grep -c '\[WARN\]' <<<"$out")" -eq 1 ] \
         && grep -q '\[WARN\] No stock file of OS .* was supplied' <<<"$out"; then
        code=0
      fi
      ;;
    *)
      out="$(dotnet "$TUNECHECK" "$f" --stock "$WORK/stock" --xdf-dir "$WORK/xdfs" "${expect[@]}" 2>&1)"
      code=$?
      ;;
  esac

  case "$code" in
    0) verdict="PASS";   passed=$((passed + 1)); [ -z "$RESULTS" ] || printf '%s\n' "${f#files/}" >> "$RESULTS" ;;
    1) verdict="REVIEW"; review=$((review + 1)) ;;
    *) verdict="FAIL";   failed=$((failed + 1)) ;;
  esac

  echo "[$verdict] $f"
  rows+="| \`$f\` | **$verdict** |"$'\n'
  details+=$'\n'"<details><summary>$verdict: <code>$f</code></summary>"$'\n\n```\n'"$out"$'\n```\n\n</details>\n'
done < <(git diff -z --name-only --diff-filter=AMR "$BASE"...HEAD -- files)

{
  echo "## BIN file checks"
  echo
  if [ $((passed + review + failed + skipped)) -eq 0 ]; then
    echo "No BIN files were added or changed in this pull request."
  else
    echo "**$passed passed, $review need a maintainer's review, $failed failed, $skipped skipped.**"
    echo
    echo "- **FAIL**: the file is not a sound image, is filed under the wrong OS id, or (P01/P59) has OS code that differs from stock. It must not be merged."
    echo "- **REVIEW**: nothing is wrong that a machine can see, but something needs a person (no stock file to compare with, edits outside the documented tables, unusual values)."
    echo "- **PASS** means a sound image of the right OS (for a tune: with only calibration changed). A BIN in stock/ is judged on that alone, not compared with other stock files; the CVN step checks it is GM's. It does not mean a file is safe for an engine."
    echo
    echo "| file | result |"
    echo "|---|---|"
    printf '%s' "$rows"
    echo
    printf '%s\n' "$details"
  fi
} >> "$SUMMARY"

rm -rf "$WORK"

if [ "$failed" -gt 0 ]; then
  echo "::error::$failed BIN file(s) failed their check. See the job summary."
  exit 1
fi
exit 0
