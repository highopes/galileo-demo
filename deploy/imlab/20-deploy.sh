#!/usr/bin/env bash
# Install or upgrade the release with the image and settings from kup.conf.imlab:
#
#   bash deploy/imlab/20-deploy.sh                # run one replica
#   bash deploy/imlab/20-deploy.sh --replicas 0   # install without starting the application
#
# The host is public as soon as the Ingress exists. A first installation therefore
# starts with 0 replicas, and the application is started only after the shared
# authentication has been checked. If an unauthenticated request is ever answered,
# the application is scaled to 0.
set -euo pipefail
source "$(dirname "$0")/lib.sh"
REPLICAS=1
case "${1:-}" in
  "") ;;
  --replicas) REPLICAS="${2:-}"; [[ "$REPLICAS" =~ ^[01]$ ]] || die "--replicas must be 0 or 1" ;;
  *) die "usage: $0 [--replicas 0|1]" ;;
esac
start_log deploy
load_settings
kc get "secret/$RELEASE-tls" "secret/$RELEASE-registry" "secret/$RELEASE-runtime" "configmap/$RELEASE-prompt" >/dev/null \
  || die "run 10-prepare-namespace.sh first"
if [[ "$MODE" == direct ]]; then
  kc get "secret/$RELEASE-ao" configmap/ao-internal-ca >/dev/null || die "run 10-prepare-namespace.sh first"
fi

started="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
check_auth_service
running="$(kc get deployment "$RELEASE" -o jsonpath='{.spec.replicas}' 2>/dev/null || true)"
if [[ "${running:-0}" == 0 || "$REPLICAS" == 0 ]]; then
  deploy_release 0
  check_ingress_object "$started"
fi
if [[ "$REPLICAS" == 1 ]]; then
  if [[ "${running:-0}" == 0 ]]; then
    log "authentication is in place; starting the application"
    kc scale "deployment/$RELEASE" --replicas=1 >/dev/null
    guard_exposure
  fi
  deploy_release 1
  check_ingress_object "$started"
  guard_exposure
fi
kc get pods -o wide
log "done"
