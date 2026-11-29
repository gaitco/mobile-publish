#!/usr/bin/env bash
# Guarded batch store publication: TSV columns are <name> <absolute-app-module>.
# Old arbitrary APK manifests cannot prove Crashlytics/source/signing evidence.
set -uo pipefail
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
MANIFEST="${1:-$SCRIPT_DIR/apps.tsv}"
[ -f "$MANIFEST" ] || { echo 'missing reviewed app-module manifest' >&2; exit 1; }
failed=0
while IFS=$'\t' read -r name app extra; do
  case "${name:-}" in ''|\#*) continue ;; esac
  if [ -n "${extra:-}" ] || [[ "${app:-}" != /* ]] || [ ! -f "$app/mobile-publish.release.json" ]; then
    echo 'batch entry needs an absolute app module with a reviewed release profile' >&2
    failed=1
    continue
  fi
  if ! (cd "$app" && bash "$SCRIPT_DIR/publish.sh" --prepare && bash "$SCRIPT_DIR/publish.sh" --upload-prepared); then
    failed=1
  fi
done < "$MANIFEST"
exit "$failed"
