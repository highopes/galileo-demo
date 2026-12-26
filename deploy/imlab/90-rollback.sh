#!/usr/bin/env bash
# Roll the release back. Image, settings and instrumentation return to the chosen
# revision; Secrets and the supervisor prompt keep their current content.
#
#   bash deploy/imlab/90-rollback.sh              # previous revision
#   bash deploy/imlab/90-rollback.sh <revision>
set -euo pipefail
source "$(dirname "$0")/lib.sh"
start_log rollback
load_settings
helm -n "$NS" history "$RELEASE" --max 10
current="$(helm -n "$NS" history "$RELEASE" -o json | jq -r '[.[] | select(.status == "deployed")][-1].revision')"
target="${1:-$((current - 1))}"
[[ "$target" =~ ^[1-9][0-9]*$ && "$target" != "$current" ]] || die "usage: $0 [revision other than $current]"
mode="$(release_value .instrumentation "$target")"
[[ "$mode" =~ ^(none|direct)$ ]] || die "revision $target not found"
set_mode "$mode"

check_auth_service
if [[ "$MODE" == direct ]]; then ensure_ao_objects; fi
log "helm rollback $RELEASE $target (instrumentation $MODE)"
helm -n "$NS" rollback "$RELEASE" "$target" --wait --timeout 10m
config_set IMLAB_AO_INSTRUMENTATION "$MODE"
if [[ "$MODE" == none ]]; then remove_ao_objects; fi

if [[ "$(kc get deployment "$RELEASE" -o jsonpath='{.spec.replicas}')" == 0 ]]; then
  log "revision $target had 0 replicas: the application is stopped"
else
  guard_exposure
fi
if [[ "$(release_value '.image.repository + "@" + .image.digest')" != "$GALILEO_IMAGE_REF" ]]; then
  log "NOTE  the image now differs from GALILEO_IMAGE_REF in kup.conf.imlab; update it before the next 20-deploy.sh"
fi
helm -n "$NS" history "$RELEASE" --max 3
log "done"
