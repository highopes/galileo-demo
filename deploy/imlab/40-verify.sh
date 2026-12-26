#!/usr/bin/env bash
# Verify the IM Lab deployment in its current instrumentation mode:
#
#   bash deploy/imlab/40-verify.sh          # Pod, outbound network, isolation, authentication
#   bash deploy/imlab/40-verify.sh --chat   # also ask the six demo questions (calls the model)
set -euo pipefail
source "$(dirname "$0")/lib.sh"
CHAT=0
case "${1:-}" in
  "") ;;
  --chat) CHAT=1 ;;
  *) die "usage: $0 [--chat]" ;;
esac
start_log verify
load_settings
fail=0
pass() { log "PASS  $*"; }
bad()  { log "FAIL  $*"; fail=1; }
in_pod() { kc exec "deployment/$RELEASE" -c banking-chatbot -- "$@"; }

log "instrumentation: $MODE"
if kc rollout status "deployment/$RELEASE" --timeout=60s >/dev/null 2>&1; then pass "Deployment ready"; else bad "Deployment not ready"; fi
[[ "$(release_value .instrumentation)" == "$MODE" ]] && pass "release matches kup.conf.imlab" \
  || bad "release and kup.conf.imlab use different instrumentation; run 30-switch-instrumentation.sh"
[[ "$(kc get deployment "$RELEASE" -o jsonpath='{.spec.template.spec.containers[0].image}')" == "$GALILEO_IMAGE_REF" ]] \
  && pass "image matches kup.conf.imlab" || bad "running image differs from kup.conf.imlab"

if in_pod python pod_network_smoke.py; then pass "in-Pod checks"; else bad "in-Pod checks"; fi

ao_objects="$(kc get "secret/$RELEASE-ao" configmap/ao-internal-ca --ignore-not-found -o name | wc -l)"
if [[ "$MODE" == none ]]; then
  [[ "$ao_objects" -eq 0 ]] && pass "no AO key or CA in the namespace" || bad "AO key or CA still in the namespace"
  mentions="$(kc logs "deployment/$RELEASE" -c banking-chatbot --tail=-1 | grep -ciE 'failed to start splunk|galileo|splunk_ao' || true)"
  [[ "$mentions" == 0 ]] && pass "application log has no AO activity" || bad "application log mentions the AO SDK ($mentions lines)"
else
  [[ "$ao_objects" -eq 2 ]] && pass "AO key and CA present" || bad "AO key or CA missing"
fi

(check_auth_service) || fail=1
ingress_target
codes="$(unauthenticated_codes)"
if [[ "$codes" == "401 401 401 " ]]; then pass "ingress without credentials -> $codes"; else bad "ingress without credentials -> $codes"; fi
if [[ -f "${IMLAB_AUTH_SECRETS_TOOL:-}" ]]; then
  code="$(python3 "$IMLAB_AUTH_SECRETS_TOOL" curl-auth | curl -sk -o /dev/null -w '%{http_code}' -K - --resolve "$RESOLVE" "$APP_URL/")"
  [[ "$code" == 200 ]] && pass "ingress with Basic Auth -> 200" || bad "ingress with Basic Auth -> $code"
else
  log "SKIP  ingress with Basic Auth (IMLAB_AUTH_SECRETS_TOOL is not set)"
fi

if [[ $CHAT == 1 ]]; then
  if kc exec -i "deployment/$RELEASE" -c banking-chatbot -- python - < "$IMLAB_ROOT/deploy/imlab/ask_questions.py"; then
    pass "demo questions behave as the current prompt predicts"
  else
    bad "demo questions"
  fi
fi

if [[ $fail == 0 ]]; then log "ALL PASS"; else log "SOME CHECKS FAILED"; exit 1; fi
