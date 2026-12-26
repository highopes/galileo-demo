#!/usr/bin/env bash
# Show or change the Splunk AO instrumentation of the IM Lab deployment:
#
#   bash deploy/imlab/30-switch-instrumentation.sh status
#   bash deploy/imlab/30-switch-instrumentation.sh direct   # trace with the SDK
#   bash deploy/imlab/30-switch-instrumentation.sh none     # default: AO cannot see the application
#
# The choice is saved in kup.conf.imlab. Switching replaces the Pod, so open chats are
# lost; the supervisor prompt is kept.
set -euo pipefail
source "$(dirname "$0")/lib.sh"
TARGET="${1:-status}"
[[ "$TARGET" =~ ^(none|direct|status)$ && $# -le 1 ]] || die "usage: $0 none|direct|status"

show_status() {
  local objects
  objects="$(kc get "secret/$RELEASE-ao" configmap/ao-internal-ca --ignore-not-found -o name | tr '\n' ' ')"
  log "configured (kup.conf.imlab): $MODE"
  log "release:                     $(release_value .instrumentation)"
  log "running Pod:                 $(kc exec "deployment/$RELEASE" -c banking-chatbot -- printenv AO_INSTRUMENTATION 2>/dev/null || echo 'not running')"
  log "AO objects in $NS: ${objects:-none}"
  log "supervisor prompt:           $(kc get configmap "$RELEASE-prompt" -o jsonpath='{.data.SUPERVISOR_PROMPT_PROFILE}')"
}

if [[ "$TARGET" == status ]]; then
  load_settings
  show_status
  exit 0
fi

start_log "switch-$TARGET"
load_settings
set_mode "$TARGET"
config_set IMLAB_AO_INSTRUMENTATION "$TARGET"
here="$(dirname "$0")"
# The Pod must never reference AO objects that do not exist: create them before the
# upgrade, and remove them after it.
if [[ "$TARGET" == direct ]]; then
  bash "$here/10-prepare-namespace.sh"
  bash "$here/20-deploy.sh"
else
  bash "$here/20-deploy.sh"
  bash "$here/10-prepare-namespace.sh"
fi
show_status
log "Open a new chat: chats from before the switch are gone."
