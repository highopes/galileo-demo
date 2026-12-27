#!/usr/bin/env bash
# Prepare the application namespace (idempotent): namespace, TLS, image pull Secret,
# runtime Secret and supervisor prompt; plus the AO key and CA for direct, which are
# removed for none. Writes only to IMLAB_NAMESPACE.
#
#   bash deploy/imlab/10-prepare-namespace.sh                  # keeps the current prompt
#   bash deploy/imlab/10-prepare-namespace.sh --reset-prompt   # restores the configured prompt
#
# Run it again, followed by 20-deploy.sh, after changing a key in kup.conf.imlab.
set -euo pipefail
source "$(dirname "$0")/lib.sh"
RESET_PROMPT=0
case "${1:-}" in
  "") ;;
  --reset-prompt) RESET_PROMPT=1 ;;
  *) die "usage: $0 [--reset-prompt]" ;;
esac
start_log prepare-namespace
load_settings

log "namespace $NS"
kubectl create namespace "$NS" --dry-run=client -o yaml | apply_stdin
kubectl label namespace "$NS" app.kubernetes.io/part-of=multi-agent-bank --overwrite >/dev/null

if kc get secret "$RELEASE-tls" >/dev/null 2>&1; then
  log "TLS secret $RELEASE-tls (reused)"
else
  log "TLS secret $RELEASE-tls: new self-signed certificate, 3 years"
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  openssl req -x509 -newkey rsa:2048 -nodes -days 1095 -subj "/CN=$IMLAB_APP_HOST" \
    -addext "subjectAltName=DNS:$IMLAB_APP_HOST" -keyout "$tmp/tls.key" -out "$tmp/tls.crt" 2>/dev/null
  kc create secret tls "$RELEASE-tls" --cert="$tmp/tls.crt" --key="$tmp/tls.key" >/dev/null
fi
kc get secret "$RELEASE-tls" -o jsonpath='{.data.tls\.crt}' | base64 -d | openssl x509 -noout -enddate | sed 's/^/  /'

log "secret $RELEASE-registry"
printf '%s\0%s\0%s' "$GALILEO_REGISTRY_SERVER" "$GALILEO_REGISTRY_USERNAME" "$GALILEO_REGISTRY_PASSWORD" \
  | python3 -c '
import base64, json, sys
server, user, password = sys.stdin.read().split("\0")
auth = base64.b64encode(f"{user}:{password}".encode()).decode()
json.dump({"auths": {server: {"username": user, "password": password, "auth": auth}}}, sys.stdout)' \
  | kc create secret generic "$RELEASE-registry" --type=kubernetes.io/dockerconfigjson \
    --from-file=.dockerconfigjson=/dev/stdin --dry-run=client -o yaml | apply_stdin

log "secret $RELEASE-runtime"
printf 'APP_MODEL_API_KEY=%s\nPINECONE_API_KEY=%s\n' "$GALILEO_APP_MODEL_API_KEY" "$GALILEO_PINECONE_API_KEY" \
  | kc create secret generic "$RELEASE-runtime" --from-env-file=/dev/stdin --dry-run=client -o yaml | apply_stdin

if [[ $RESET_PROMPT == 0 ]] && kc get configmap "$RELEASE-prompt" >/dev/null 2>&1; then
  log "prompt $RELEASE-prompt (kept: $(kc get configmap "$RELEASE-prompt" -o jsonpath='{.data.SUPERVISOR_PROMPT_PROFILE}'))"
else
  case "$GALILEO_SUPERVISOR_PROMPT_PROFILE:$GALILEO_BASELINE_PROMPT_VARIANT" in
    baseline:qwen) profile=custom; prompt_file="$IMLAB_ROOT/app/prompts/supervisor-baseline-qwen.txt" ;;
    baseline:openai) profile=custom; prompt_file="$IMLAB_ROOT/app/prompts/supervisor-baseline-openai.txt" ;;
    baseline:official) profile=baseline; prompt_file=/dev/null ;;
    improved:*) profile=improved; prompt_file=/dev/null ;;
    *) die "GALILEO_SUPERVISOR_PROMPT_PROFILE / GALILEO_BASELINE_PROMPT_VARIANT: unsupported combination" ;;
  esac
  log "prompt $RELEASE-prompt (set to $profile)"
  kc create configmap "$RELEASE-prompt" --from-literal=SUPERVISOR_PROMPT_PROFILE="$profile" \
    --from-literal=SUPERVISOR_PROMPT_CUSTOM="$(cat "$prompt_file")" --dry-run=client -o yaml | apply_stdin
fi

if [[ "$MODE" == direct ]]; then ensure_ao_objects; else remove_ao_objects; fi

kc get secret,configmap -o custom-columns=KIND:.kind,NAME:.metadata.name --no-headers \
  | grep -vE 'kube-root-ca.crt|sh\.helm\.release' | sed 's/^/  /'
log "done"
