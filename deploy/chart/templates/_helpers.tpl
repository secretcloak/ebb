{{- define "ebb.name" -}}
{{- if contains .Chart.Name .Release.Name }}{{ .Release.Name | trunc 50 | trimSuffix "-" }}
{{- else }}{{ printf "%s-%s" .Release.Name .Chart.Name | trunc 50 | trimSuffix "-" }}{{ end }}
{{- end }}

{{- define "ebb.select" -}}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "ebb.labels" -}}
{{ include "ebb.select" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}

{{- define "ebb.secret" -}}
{{ .Values.gateway.existingSecret | default (include "ebb.name" .) }}
{{- end }}

{{- define "ebb.serverNamespace" -}}
{{ .Values.servers.namespace | default .Release.Namespace }}
{{- end }}

{{- define "ebb.serverLabels" -}}
{{- if .Values.practice.enabled -}}
app.kubernetes.io/instance={{ .Release.Name }},app.kubernetes.io/component=stand-in
{{- else }}{{ .Values.servers.labels }}{{ end }}
{{- end }}

{{/* The labels as a map. NetworkPolicy does not know the short form. */}}
{{- define "ebb.serverMatch" -}}
{{- range splitList "," (include "ebb.serverLabels" .) }}
{{- $pair := splitn "=" 2 . }}
{{- if not $pair._1 }}{{ fail (printf "servers.protect needs labels like name=value, not %q" .) }}{{ end }}
{{ trim $pair._0 }}: {{ trim $pair._1 | quote }}
{{- end }}
{{- end }}

{{- define "ebb.locked" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities: { drop: [ALL] }
{{- end }}
