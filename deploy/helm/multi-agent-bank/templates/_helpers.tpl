{{- define "bank.selector" -}}
app.kubernetes.io/name: multi-agent-bank
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "bank.labels" -}}
{{ include "bank.selector" . }}
app.kubernetes.io/part-of: multi-agent-bank
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end -}}

{{- define "bank.image" -}}
{{- $digest := required "image.digest is required" .Values.image.digest -}}
{{- if not (regexMatch "^sha256:[0-9a-f]{64}$" $digest) -}}{{- fail "image.digest must be sha256:<64 hex>; tags are not accepted" -}}{{- end -}}
{{ required "image.repository is required" .Values.image.repository }}@{{ $digest }}
{{- end -}}

{{/* "true" for direct, empty for none; any other value stops the deployment. */}}
{{- define "bank.direct" -}}
{{- if eq .Values.instrumentation "direct" -}}true
{{- else if ne .Values.instrumentation "none" -}}{{- fail "instrumentation must be none or direct" -}}
{{- end -}}
{{- end -}}
