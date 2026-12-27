# shellcheck shell=bash
# Shared helpers for deploy/imlab. Run the numbered scripts with "bash <script>";
# do not source them into an interactive shell (they use set -euo pipefail).
#
# All settings come from one private file, kup.conf.imlab. Secret values only
# travel through pipes: never into Helm values, command-line arguments or logs.

IMLAB_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CONFIG_FILE="${KUP_CONFIG:-$IMLAB_ROOT/kup.conf.imlab}"
CHART_DIR="$IMLAB_ROOT/deploy/helm/multi-agent-bank"
LOG_DIR="$IMLAB_ROOT/.work/logs"

log()  { printf '%s %s\n' "$(date '+%H:%M:%S')" "$*"; }
die()  { log "ERROR: $*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || die "missing required command: $1"; }

start_log() {
  mkdir -p "$LOG_DIR"
  chmod 700 "$IMLAB_ROOT/.work" "$LOG_DIR"
  LOG_FILE="$LOG_DIR/$1-$(date '+%Y%m%d-%H%M%S').log"
  exec > >(tee -a "$LOG_FILE") 2>&1
  log "log: ${LOG_FILE#"$IMLAB_ROOT"/}"
}

require_settings() {
  local name value
  for name in "$@"; do
    value="${!name:-}"
    [[ -n "$value" && "$value" != "ReplaceMe" ]] || die "setting is empty or still a placeholder: $name"
  done
}

load_settings() {
  local tool
  for tool in kubectl helm jq openssl curl python3; do need "$tool"; done
  [[ -f "$CONFIG_FILE" ]] || die "private config not found: $CONFIG_FILE (copy kup.conf.imlab.example)"
  chmod 600 "$CONFIG_FILE"
  # Not exported on purpose: child processes must not inherit the secrets.
  # shellcheck disable=SC1090
  source "$CONFIG_FILE"
  [[ "${DEPLOY_TARGET:-}" == imlab ]] || die "DEPLOY_TARGET must be imlab in $CONFIG_FILE; use ./kup for ACK"
  require_settings IMLAB_CLUSTER_UID IMLAB_NAMESPACE IMLAB_APP_HOST IMLAB_INGRESS_CLASS IMLAB_INGRESS_SERVICE \
    IMLAB_AUTH_URL IMLAB_AO_INSTRUMENTATION GALILEO_SOURCE_URL GALILEO_SOURCE_COMMIT GALILEO_IMAGE_REF \
    GALILEO_REGISTRY_SERVER GALILEO_REGISTRY_USERNAME GALILEO_REGISTRY_PASSWORD GALILEO_APP_MODEL_PROVIDER \
    GALILEO_APP_MODEL_NAME GALILEO_APP_MODEL_BASE_URL GALILEO_APP_MODEL_API_KEY GALILEO_MODEL_REQUEST_TIMEOUT \
    GALILEO_MODEL_MAX_RETRIES GALILEO_PINECONE_API_KEY GALILEO_PINECONE_INDEX_NAME GALILEO_PINECONE_NAMESPACE \
    GALILEO_PINECONE_TEXT_FIELD GALILEO_SUPERVISOR_PROMPT_PROFILE GALILEO_BASELINE_PROMPT_VARIANT
  [[ "$GALILEO_IMAGE_REF" =~ ^${GALILEO_REGISTRY_SERVER//./\\.}/[^@:]+@sha256:[0-9a-f]{64}$ ]] \
    || die "GALILEO_IMAGE_REF must be <GALILEO_REGISTRY_SERVER>/<repository>@sha256:<digest>; tags are not accepted"
  # Optional, so that configuration files from before the setting keep working.
  GATEWAY_HEADERS="${IMLAB_MODEL_GATEWAY_HEADERS:-false}"
  [[ "$GATEWAY_HEADERS" =~ ^(true|false)$ ]] || die "IMLAB_MODEL_GATEWAY_HEADERS must be true or false"
  [[ "$IMLAB_INGRESS_SERVICE" == */* ]] || die "IMLAB_INGRESS_SERVICE must be <namespace>/<service>"

  NS="$IMLAB_NAMESPACE"
  RELEASE="$IMLAB_NAMESPACE"
  set_mode "$IMLAB_AO_INSTRUMENTATION"
  assert_imlab_cluster
}

# Select the instrumentation mode; AO settings are only required for direct.
set_mode() {
  MODE="$1"
  case "$MODE" in
    none) ;;
    direct)
      require_settings IMLAB_AO_CONSOLE_URL IMLAB_AO_API_URL IMLAB_AO_CA_CONFIGMAP IMLAB_AO_API_KEY \
        IMLAB_AO_PROJECT IMLAB_AO_AGENT_STREAM
      [[ "$IMLAB_AO_CA_CONFIGMAP" == */* ]] || die "IMLAB_AO_CA_CONFIGMAP must be <namespace>/<configmap>"
      ;;
    *) die "IMLAB_AO_INSTRUMENTATION must be none or direct, not '$MODE'" ;;
  esac
}

assert_imlab_cluster() {
  local uid
  uid="$(kubectl get namespace kube-system -o jsonpath='{.metadata.uid}')" || die "cannot reach the cluster"
  [[ "$uid" == "$IMLAB_CLUSTER_UID" ]] \
    || die "the current kubectl context is not the IM Lab cluster (kube-system UID differs); nothing was changed"
}

kc() { kubectl -n "$NS" "$@"; }

# Idempotent create-or-update of an object read from stdin.
apply_stdin() { kubectl apply -f - >/dev/null; }

config_set() { # KEY VALUE (non-secret)
  python3 - "$CONFIG_FILE" "$1" "$2" <<'PY'
import os, sys, tempfile
from pathlib import Path

path, key, value = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
hits = [i for i, line in enumerate(lines) if line.split("=", 1)[0] == key]
if len(hits) != 1:
    raise SystemExit(f"{path.name} must contain {key} exactly once")
lines[hits[0]] = f'{key}="{value}"\n'
with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix="kup.conf.imlab.", delete=False) as handle:
    handle.writelines(lines)
os.chmod(handle.name, 0o600)
os.replace(handle.name, path)
PY
}

# --- Splunk AO objects: they exist only while instrumentation is direct ------

ensure_ao_objects() {
  local ca_ns="${IMLAB_AO_CA_CONFIGMAP%%/*}" ca_name="${IMLAB_AO_CA_CONFIGMAP#*/}" ca
  log "AO internal CA: read-only copy of $ca_ns/$ca_name to ConfigMap ao-internal-ca"
  ca="$(kubectl -n "$ca_ns" get configmap "$ca_name" -o jsonpath='{.data.ca\.crt}')"
  printf '%s\n' "$ca" | openssl x509 -noout -subject -enddate | sed 's/^/  /'
  printf '%s\n' "$ca" | kc create configmap ao-internal-ca --from-file=ca.crt=/dev/stdin --dry-run=client -o yaml | apply_stdin
  log "secret $RELEASE-ao"
  printf '%s' "$IMLAB_AO_API_KEY" | kc create secret generic "$RELEASE-ao" \
    --from-file=SPLUNK_AO_API_KEY=/dev/stdin --dry-run=client -o yaml | apply_stdin
}

remove_ao_objects() {
  log "removing AO objects from $NS (instrumentation is none)"
  kc delete secret "$RELEASE-ao" --ignore-not-found
  kc delete configmap ao-internal-ca --ignore-not-found
}

# --- Helm ----------------------------------------------------------------------

deploy_release() { # REPLICAS
  local secrets_version
  secrets_version="$(kc get secret "$RELEASE-runtime" -o jsonpath='{.metadata.resourceVersion}')"
  [[ "$MODE" == direct ]] \
    && secrets_version+="-$(kc get secret "$RELEASE-ao" -o jsonpath='{.metadata.resourceVersion}')"
  log "helm upgrade --install $RELEASE (instrumentation $MODE, replicas $1)"
  jq -n \
    --argjson replicas "$1" --argjson headers "$GATEWAY_HEADERS" --arg mode "$MODE" --arg image "${GALILEO_IMAGE_REF%@*}" --arg digest "${GALILEO_IMAGE_REF#*@}" \
    --arg url "$GALILEO_SOURCE_URL" --arg commit "$GALILEO_SOURCE_COMMIT" --arg secrets "$secrets_version" \
    --arg provider "$GALILEO_APP_MODEL_PROVIDER" --arg model "$GALILEO_APP_MODEL_NAME" --arg base "$GALILEO_APP_MODEL_BASE_URL" \
    --arg timeout "$GALILEO_MODEL_REQUEST_TIMEOUT" --arg retries "$GALILEO_MODEL_MAX_RETRIES" \
    --arg index "$GALILEO_PINECONE_INDEX_NAME" --arg pns "$GALILEO_PINECONE_NAMESPACE" --arg field "$GALILEO_PINECONE_TEXT_FIELD" \
    --arg class "$IMLAB_INGRESS_CLASS" --arg host "$IMLAB_APP_HOST" --arg auth "$IMLAB_AUTH_URL" \
    --arg console "${IMLAB_AO_CONSOLE_URL:-}" --arg api "${IMLAB_AO_API_URL:-}" --arg otlp "${IMLAB_AO_OTLP_ENDPOINT:-}" \
    --arg project "${IMLAB_AO_PROJECT:-}" --arg stream "${IMLAB_AO_AGENT_STREAM:-}" '
    {replicaCount: $replicas, instrumentation: $mode, image: {repository: $image, digest: $digest},
     source: {url: $url, commit: $commit}, secretsVersion: $secrets,
     model: {provider: $provider, name: $model, baseUrl: $base, requestTimeout: $timeout, maxRetries: $retries,
             gatewayHeaders: $headers},
     pinecone: {indexName: $index, namespace: $pns, textField: $field},
     ingress: {className: $class, host: $host, authUrl: $auth}}
    + (if $mode == "direct" then {ao: {consoleUrl: $console, apiUrl: $api, otlpEndpoint: $otlp,
                                       project: $project, agentStream: $stream}} else {} end)' \
    | helm upgrade --install "$RELEASE" "$CHART_DIR" -n "$NS" -f - --history-max 20 --wait --timeout 10m \
    | grep -E '^(STATUS|REVISION):'
}

release_value() { helm -n "$NS" get values "$RELEASE" ${2:+--revision "$2"} -o json 2>/dev/null | jq -r "$1"; }

# --- Authentication gate ---------------------------------------------------------

# Unauthenticated requests to the shared authentication service must get 401. Nodes
# do not resolve *.svc.cluster.local, so ask the Service ClusterIP.
check_auth_service() {
  local service namespace port ip code
  [[ "$IMLAB_AUTH_URL" =~ ^http://([a-z0-9-]+)\.([a-z0-9-]+)\.svc\.cluster\.local:([0-9]+)/$ ]] \
    || die "IMLAB_AUTH_URL must be http://<service>.<namespace>.svc.cluster.local:<port>/"
  service="${BASH_REMATCH[1]}" namespace="${BASH_REMATCH[2]}" port="${BASH_REMATCH[3]}"
  ip="$(kubectl -n "$namespace" get service "$service" -o jsonpath='{.spec.clusterIP}')"
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "http://$ip:$port/" || true)"
  [[ "$code" == 401 ]] || die "shared authentication service answered $code without credentials (expected 401)"
  log "PASS  shared authentication service -> 401 without credentials"
}

# curl arguments that reach the application through the shared ingress NodePort.
ingress_target() {
  local port node
  port="$(kubectl -n "${IMLAB_INGRESS_SERVICE%%/*}" get service "${IMLAB_INGRESS_SERVICE#*/}" \
    -o jsonpath='{.spec.ports[?(@.name=="https")].nodePort}')"
  node="$(kubectl get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')"
  APP_URL="https://$IMLAB_APP_HOST:$port"
  RESOLVE="$IMLAB_APP_HOST:$port:$node"
}

GUARDED_PATHS=(/ /project/settings "/ws/socket.io/?EIO=4&transport=polling")

unauthenticated_codes() {
  local path
  for path in "${GUARDED_PATHS[@]}"; do
    curl -sk -o /dev/null -w '%{http_code} ' --max-time 10 --resolve "$RESOLVE" "$APP_URL$path" || true
  done
}

# Wait until every path answers 401 without credentials. Any answer from the
# application itself means that it is exposed: stop it before doing anything else.
guard_exposure() {
  local codes=""
  ingress_target
  for _ in $(seq 1 180); do
    codes="$(unauthenticated_codes)"
    if [[ "$codes" =~ (^|\ )[23][0-9][0-9]\  ]]; then
      kc scale "deployment/$RELEASE" --replicas=0
      die "unauthenticated requests were answered ($codes): the application was scaled to 0"
    fi
    [[ "$codes" == "401 401 401 " ]] && { log "PASS  ingress without credentials -> $codes(${GUARDED_PATHS[*]})"; return 0; }
    sleep 1
  done
  die "ingress without credentials -> $codes(expected 401 for every path)"
}

check_ingress_object() { # SINCE (UTC, RFC 3339)
  local actual failed
  actual="$(kc get ingress "$RELEASE" -o jsonpath='{.metadata.annotations.nginx\.ingress\.kubernetes\.io/auth-url}')"
  [[ "$actual" == "$IMLAB_AUTH_URL" ]] || die "Ingress $RELEASE has no correct auth-url annotation"
  sleep 5
  failed="$(kc get events -o json | jq -r --arg since "$1" '[.items[]
    | select(.involvedObject.kind == "Ingress" and (.reason | test("AnnotationParsingFailed")))
    | select((.lastTimestamp // .eventTime // "") >= $since)] | length')"
  [[ "$failed" == 0 ]] || die "ingress-nginx reported AnnotationParsingFailed; see: kubectl -n $NS get events"
  log "PASS  Ingress has auth-url and no annotation errors"
}
