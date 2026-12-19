#!/usr/bin/env bash
# map-check: a structural change must update docs/architecture.md in the same branch.
# usage: .factory/tools/map-check.sh [base]   (default origin/main). Exit 1 = map not updated.
# Structural paths: the company's own code (below) plus each project's `.factory-map` (one regex per line,
# relative to that project's folder; `#` comments; a line `added:<regex>` counts only added or removed files).
# Maps inside .factory/ (the project template) are not projects.
set -euo pipefail
# --no-renames: a moved file counts under its old path too (otherwise a rename shows only the new one)
cd "$(git rev-parse --show-toplevel)"
base=${1:-origin/main}
company='^\.factory/(team_lead|gate)\.py$'
files=$(git diff --no-renames --name-only --diff-filter=ACDMR "$base"...HEAD)
added=$(git diff --no-renames --name-only --diff-filter=AD "$base"...HEAD)

# match: <changed paths> <project prefix> <regex>  -> prints the matching repo paths
match() {
  local prefix=$2 rx=$3
  printf '%s\n' "$1" | while IFS= read -r f; do
    [ -n "$f" ] || continue
    case $f in "$prefix"*) ;; *) continue ;; esac
    if printf '%s\n' "${f#"$prefix"}" | grep -qE -- "$rx"; then printf '%s\n' "$f"; fi
  done
}

structural=$(
  match "$files" "" "$company"
  git ls-files -- '.factory-map' '*/.factory-map' ':!:.factory/**' | while IFS= read -r map; do
    dir=$(dirname "$map"); prefix=""; [ "$dir" = . ] || prefix="$dir/"
    while IFS= read -r rx || [ -n "$rx" ]; do
      case $rx in ''|'#'*) continue ;; added:*) match "$added" "$prefix" "${rx#added:}" ;; *) match "$files" "$prefix" "$rx" ;; esac
    done < "$map"
  done | cat
)
structural=$(printf '%s\n' "$structural" | sed '/^$/d' | sort -u)
if [ -z "$structural" ]; then echo "map: unchanged (no structural change)"; exit 0; fi
if echo "$files" | grep -qx 'docs/architecture.md'; then echo "map: changed and updated"; echo "$structural"; exit 0; fi
echo "map: STRUCTURAL CHANGE WITHOUT MAP UPDATE"; echo "$structural"
echo "-> update docs/architecture.md in this branch"; exit 1
