"""Maintainer tool: refresh the application resources from a pinned Eagle checkout."""

import argparse
import subprocess
from pathlib import Path

import yaml

root = Path(__file__).resolve().parents[1]
chart = root / "obstackctl/assets/chart"
parser = argparse.ArgumentParser()
parser.add_argument("eagle", type=Path)
eagle = parser.parse_args().eagle
docs = list(
    yaml.safe_load_all(
        subprocess.check_output(["kubectl", "kustomize", eagle / "deploy/serverless"])
    )
)
docs.extend(
    yaml.safe_load_all((eagle / "deploy/kubernetes/staging/eaglesre.yaml").read_text())
)
images = {
    "obstack-auth": "auth",
    "eagle-piper": "piper",
    "eagle-server": "api",
    "eagle-frontend": "ui",
    "eaglesre": "sre",
    "eagle-builder": "builder",
    "eagle-functions": "runtime",
    "eagle-config-publisher": "publisher",
    "eagle-vector-triggers": "triggers",
}
# Stable templates keep all secret values outside Helm release history.
# The console's starting points for security monitors are also what an
# installation creates, so the two cannot drift apart.
security = root / "obstackctl/assets/blueprints/security"
security.mkdir(exist_ok=True)
(security / "monitors.json").write_bytes(
    (eagle / "frontend/src/features/monitors/securityMonitors.json").read_bytes()
)
# The dashboards a new installation starts with are the console's presets.
(root / "obstackctl/assets/blueprints/dashboards.json").write_bytes(
    (eagle / "frontend/src/features/dashboards/presetBlueprints.json").read_bytes()
)
for doc in docs:
    name = doc["metadata"]["name"]
    kind = doc["kind"]
    if kind in {"Namespace", "Ingress"}:
        continue
    doc["metadata"].pop("namespace", None)
    if kind == "ClusterRoleBinding":
        doc["metadata"]["name"] = "obstack-tokenreview-NSPLACE"
        doc["subjects"][0]["namespace"] = "NSPLACE"
    phase = 0
    if kind in {"StatefulSet", "Deployment"}:
        pod = doc["spec"]["template"]["spec"]
        if name == "eaglesre-postgres":
            pod["securityContext"].pop("appArmorProfile", None)
        if name == "eagle-builder":
            doc["spec"]["replicas"] = "BUILDREPLICAS"
        if name == "obstack-auth":
            phase = 1
        if kind == "Deployment" and name != "obstack-auth":
            phase = 2
        if name == "eagle-pipeline":
            phase = 3
        if name in {"obstack-auth", "eagle-server", "eagle-pipeline"}:
            pod["hostAliases"] = [
                {"ip": "GITSERVICE", "hostnames": ["git.DOMAINPLACE"]}
            ]
        for c in pod["containers"]:
            key = images.get(c["image"].split(":")[0]) or (
                "sre" if name == "eaglesre" else None
            )
            if key:
                c["image"] = "IMAGEPLACE" + key
                c["imagePullPolicy"] = "IfNotPresent"
            if name == "eagle-functions":
                next(
                    env for env in c["env"] if env["name"] == "EAGLE_RUNTIME_AUTH_URL"
                )["value"] = "http://eagle-broker:8081/internal/runtime/authorize"
            if name == "eagle-piper":
                c["args"] = ["--config", "/run/piper/piper.toml"]
                pod.setdefault("volumes", []).append(
                    {"name": "reader-config", "secret": {"secretName": "piper-config"}}
                )
                c.setdefault("volumeMounts", []).append(
                    {
                        "name": "reader-config",
                        "mountPath": "/run/piper",
                        "readOnly": True,
                    }
                )
            if name == "eagle-server":
                c["env"].append(
                    {"name": "EAGLESRE_URL", "value": "http://eaglesre:8090"}
                )
    if kind == "Service" and name == "forgejo":
        doc["spec"]["ports"].append(
            {"name": "operator-https", "port": "PORTNUM", "targetPort": "https"}
        )
    if kind == "NetworkPolicy":
        for rule in doc["spec"].get("ingress", []):
            for peer in rule.get("from", []):
                if (
                    peer.get("namespaceSelector", {})
                    .get("matchLabels", {})
                    .get("kubernetes.io/metadata.name")
                    == "ingress-nginx"
                ):
                    peer["namespaceSelector"]["matchLabels"][
                        "kubernetes.io/metadata.name"
                    ] = "kube-system"
                    peer["podSelector"] = {
                        "matchLabels": {"app.kubernetes.io/name": "traefik"}
                    }
        if name == "eagle-api-and-broker":
            doc["spec"]["ingress"][1]["from"].append(
                {"podSelector": {"matchLabels": {"app": "eaglesre"}}}
            )
    if name.startswith("eagle-pipeline-base-") and kind == "ConfigMap":
        ingest = yaml.safe_load(doc["data"]["ingest.yaml"])
        tls = {
            "enabled": True,
            "crt_file": "/run/receiver/tls.crt",
            "key_file": "/run/receiver/tls.key",
            "ca_file": "/run/receiver/ca.crt",
            "verify_certificate": True,
        }
        for protocol in ("http", "grpc"):
            ingest["sources"]["otlp"][protocol]["tls"] = tls.copy()
        for sink in ("greptime_metrics", "greptime_logs", "greptime_traces"):
            ingest["sinks"][sink]["protocol"]["batch"]["timeout_secs"] = "BATCHSECONDSPLACE"
        ingest["acknowledgements"] = {"enabled": True}
        doc["data"]["ingest.yaml"] = yaml.safe_dump(ingest, sort_keys=False)
    if kind == "StatefulSet" and name == "eagle-pipeline":
        pod["volumes"].append(
            {
                "name": "receiver-tls",
                "secret": {"secretName": "receiver-tls", "defaultMode": 288},
            }
        )
        base = next(
            v["configMap"]["name"]
            for v in pod["volumes"]
            if v.get("configMap", {}).get("name", "").startswith("eagle-pipeline-base-")
        )
        template_meta = doc["spec"]["template"]["metadata"]
        template_meta.setdefault("annotations", {})["obstack.io/ingest-config"] = "INGESTCHECKSUM"
        ingest = next(x for x in pod["containers"] if x["name"] == "ingest-vector")
        ingest["volumeMounts"].append(
            {"name": "receiver-tls", "mountPath": "/run/receiver", "readOnly": True}
        )
    if kind == "NetworkPolicy" and name == "eagle-pipeline-intake":
        doc["spec"]["ingress"][0]["from"] = [
            {"podSelector": {"matchLabels": {"app": "eagle-ingest-gateway"}}}
        ]
    if kind == "Deployment" and name == "obstack-auth":
        doc["spec"]["template"]["metadata"]["annotations"] = {
            "obstack.io/collector-tenant": "TENANTPLACE"
        }
    if name == "eagle-config":
        doc["data"].update(
            EAGLE_PUBLIC_URL="https://DOMAINPLACE:PORTNUM",
            FORGEJO_PUBLIC_URL="https://git.DOMAINPLACE:PORTNUM/",
            EAGLE_PIPELINE_GIT_URL="https://git.DOMAINPLACE:PORTNUM/obstack/pipeline.git",
            PIPER_NAMESPACE="default",
            # Host security history has its own namespace and database.
            PIPER_SECURITY_NAMESPACE="security",
            PIPER_DATABASES="default=public,security=obstack_security",
            EAGLE_BOOTSTRAP_TENANT="default",
            PIPER_GREPTIME_URL="http://greptime:4000",
            EAGLE_EGRESS_ALLOW_CIDRS="GITSERVICE/32",
        )
    if name == "obstack-auth-config":
        doc["data"].update(
            OBSTACK_AUTH_PUBLIC_URL="https://DOMAINPLACE:PORTNUM",
            OBSTACK_AUTH_HOST_PUBLIC_URL="https://DOMAINPLACE:PORTNUM",
            OBSTACK_AUTH_EGRESS_ALLOW_CIDRS="GITSERVICE/32",
        )
    if name == "obstack-auth-config":
        doc["data"]["OBSTACK_AUTH_HOST_COLLECTORS"] = "AUTHREGISTRYPLACE"
    raw = yaml.safe_dump(doc, sort_keys=False, width=120)
    raw = (
        raw.replace("{{", "{{ `{{` }}")
        .replace("NSPLACE", "{{ .Release.Namespace }}")
        .replace("PORTNUM", "{{ .Values.port }}")
        .replace("DOMAINPLACE", "{{ .Values.domain }}")
        .replace("GITSERVICE", "{{ .Values.gitServiceIP }}")
        .replace(
            "${STAGING_CONSOLE_ORIGIN}",
            "https://{{ .Values.domain }}:{{ .Values.port }}",
        )
    )
    raw = raw.replace(
        "BUILDREPLICAS", "{{ if ge (int .Values.phase) 4 }}1{{ else }}0{{ end }}"
    )
    raw = raw.replace("TENANTPLACE", "{{ .Values.tenant | quote }}").replace(
        "AUTHREGISTRYPLACE",
        """'{{ if .Values.tenant }}{"main":{"url":"https://ingest.{{ .Values.domain }}:{{ .Values.port }}","tenants":["{{ .Values.tenant }}"]{{ if ne .Values.mode "public" }},"ca_cert_file":"/run/trust/ca.crt"{{ end }}}}{{ else }}{}{{ end }}'""",
    )
    raw = raw.replace("BATCHSECONDSPLACE", '{{ ternary 0.05 1 (eq .Values.mode "local") }}')
    if kind == "StatefulSet" and name == "eagle-pipeline":
        checksum = f'{{{{ include (print $.Template.BasePath "/configmap-{base}.yaml") . | sha256sum }}}}'
        raw = raw.replace("INGESTCHECKSUM", checksum)
    for key in images.values():
        raw = raw.replace(
            "IMAGEPLACE" + key, "{{ .Values.images." + key + " | quote }}"
        )
    if name == "forgejo" and kind == "Service":
        raw = raw.replace(
            "  - name: operator-https",
            "{{- if ne (int .Values.port) 443 }}\n  - name: operator-https",
        ).replace("  selector:", "{{- end }}\n  selector:")
    if name == "eagle-server" and kind == "Deployment":
        raw = raw.replace(
            "      - env:\n",
            "      - env:\n{{- if eq .Values.mode \"public\" }}\n        - {name: EAGLE_REPLICA_ID, valueFrom: {fieldRef: {fieldPath: metadata.uid}}}\n{{- end }}\n",
            1,
        )
        raw = raw.replace(
            "        volumeMounts:\n",
            "        volumeMounts:\n{{- if eq .Values.mode \"public\" }}\n        - {mountPath: /run/eagle-license, name: license, readOnly: true}\n{{- end }}\n",
            1,
        )
        raw = raw.replace(
            "      volumes:\n",
            "      volumes:\n{{- if eq .Values.mode \"public\" }}\n      - {name: license, secret: {secretName: eagle-license, defaultMode: 288}}\n{{- end }}\n",
            1,
        )
    if phase:
        raw = (
            "{{- if ge (int .Values.phase) "
            + str(phase)
            + " }}\n"
            + raw
            + "{{- end }}\n"
        )
    if name in {
        "obstack-auth-postgres",
        "eaglesre-postgres",
        "postgres",
        "eagle-postgres",
    }:
        raw = "{{- if not .Values.externalPostgres }}\n" + raw + "{{- end }}\n"
    (chart / "templates" / f"{kind.lower()}-{name}.yaml").write_text(raw)
