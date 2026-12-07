{{- define "kubeops.labels" -}}
app.kubernetes.io/part-of: kubeops
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}

{{- define "kubeops.selector" -}}
app.kubernetes.io/name: {{ . }}
{{- end }}

{{- define "kubeops.agentImage" -}}
{{ .Values.image.agent.repository }}:{{ .Values.image.agent.tag | default .Chart.AppVersion }}
{{- end }}

{{- define "kubeops.mcpImage" -}}
{{ .Values.image.mcp.repository }}:{{ .Values.image.mcp.tag | default .Chart.AppVersion }}
{{- end }}

{{- define "kubeops.containerSecurity" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: ["ALL"]
{{- end }}

{{/* SPIFFE ID of a ServiceAccount of this release: pass (dict "root" . "sa" "kubeops-agent") */}}
{{- define "kubeops.spiffeId" -}}
spiffe://{{ .root.Values.identity.trustDomain }}/ns/{{ .root.Release.Namespace }}/sa/{{ .sa }}
{{- end }}

{{/* The agent-facing policy, with identity names swapped for SPIFFE IDs in spiffe mode. */}}
{{- define "kubeops.policyDoc" -}}
{{- $root := . -}}
{{- $p := deepCopy .Values.policy -}}
{{- if eq .Values.identity.mode "spiffe" -}}
{{- $ids := dict -}}
{{- range $name, $v := $p.identities -}}
{{- $_ := set $ids (include "kubeops.spiffeId" (dict "root" $root "sa" $name)) $v -}}
{{- end -}}
{{- $_ := set $p "identities" $ids -}}
{{- end -}}
{{- toYaml $p -}}
{{- end }}

{{/* Env and volume pieces shared by the three pods in spiffe mode. */}}
{{- define "kubeops.spiffeEnv" -}}
- {name: SPIFFE_ENDPOINT_SOCKET, value: "unix://{{ .Values.identity.socketPath }}"}
{{- end }}
{{- define "kubeops.spiffeMount" -}}
- {name: spiffe-workload-api, mountPath: {{ dir .Values.identity.socketPath }}, readOnly: true}
{{- end }}
{{- define "kubeops.spiffeVolume" -}}
- name: spiffe-workload-api
  csi: {driver: csi.spiffe.io, readOnly: true}
{{- end }}

{{/* True when the MCP server must act as the caller: spiffe identity + impersonation enabled. */}}
{{- define "kubeops.impersonating" -}}
{{- if and (eq .Values.identity.mode "spiffe") .Values.identity.impersonate.enabled -}}true{{- end -}}
{{- end }}

{{/* The Kubernetes user names (SPIFFE IDs) that are impersonated and granted read access. */}}
{{- define "kubeops.impersonatedUsers" -}}
{{- $root := . -}}
{{- $users := .Values.identity.impersonate.users -}}
{{- if not $users -}}
{{- $users = list (include "kubeops.spiffeId" (dict "root" $root "sa" "kubeops-agent")) -}}
{{- end -}}
{{- toYaml $users -}}
{{- end }}

{{/* RBAC subjects for the read permissions: the impersonated users, or the MCP ServiceAccount. */}}
{{- define "kubeops.readerSubjects" -}}
{{- if include "kubeops.impersonating" . -}}
{{- range $u := (include "kubeops.impersonatedUsers" . | fromYamlArray) }}
- kind: User
  name: {{ $u | quote }}
  apiGroup: rbac.authorization.k8s.io
{{- end }}
{{- else }}
- kind: ServiceAccount
  name: kubeops-mcp
  namespace: {{ .Release.Namespace }}
{{- end }}
{{- end }}
