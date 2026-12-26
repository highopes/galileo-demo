#!/usr/bin/env bash
# scripts/switch_prompt.sh for the IM Lab deployment. New chats use the new prompt;
# the Pod keeps running.
#
#   bash deploy/imlab/50-switch-prompt.sh status|baseline|improved
#   bash deploy/imlab/50-switch-prompt.sh custom app/prompts/supervisor-baseline-qwen.txt
set -euo pipefail
source "$(dirname "$0")/lib.sh"
load_settings
export KUBE_CONTEXT KUBE_NAMESPACE="$NS" PROMPT_CONFIGMAP="$RELEASE-prompt" PROMPT_DEPLOYMENT="$RELEASE"
KUBE_CONTEXT="$(kubectl config current-context)"
export RUNTIME_DIR="$IMLAB_ROOT/.work"
exec "$IMLAB_ROOT/scripts/switch_prompt.sh" "$@"
