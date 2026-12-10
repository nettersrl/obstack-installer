"""Maintainer tool: refresh the application resources from a pinned Eagle checkout."""
import argparse
from pathlib import Path
import subprocess
import yaml

root = Path(__file__).resolve().parents[1]
chart = root / "obstackctl/assets/chart"
parser = argparse.ArgumentParser()
parser.add_argument("eagle", type=Path)
eagle = parser.parse_args().eagle
docs = list(yaml.safe_load_all(subprocess.check_output(["kubectl", "kustomize", eagle / "deploy/serverless"])))
docs.extend(yaml.safe_load_all((eagle / "deploy/kubernetes/staging/eaglesre.yaml").read_text()))
images = {"obstack-auth": "auth", "eagle-piper": "piper", "eagle-server": "api",
          "eagle-frontend": "ui", "eaglesre": "sre", "eagle-builder": "builder",
          "eagle-functions": "runtime", "eagle-config-publisher": "publisher",
          "eagle-vector-triggers": "triggers"}
# Stable templates keep all secret values outside Helm release history.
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
        if name == "obstack-auth":
            phase = 1
        if kind == "Deployment" and name != "obstack-auth":
            phase = 2
        if name == "eagle-pipeline":
            phase = 3
        if name in {"obstack-auth","eagle-server","eagle-pipeline"}:
            pod["hostAliases"] = [{"ip":"GITSERVICE", "hostnames":["git.DOMAINPLACE"]}]
        for c in pod["containers"]:
            key = images.get(c["image"].split(":")[0]) or ("sre" if name == "eaglesre" else None)
            if key:
                c["image"] = "IMAGEPLACE" + key
                c["imagePullPolicy"] = "IfNotPresent"
            if name == "eagle-piper":
                c["args"] = ["--config","/run/piper/piper.toml"]
                pod.setdefault("volumes",[]).append({"name":"reader-config","secret":{"secretName":"piper-config"}})
                c.setdefault("volumeMounts",[]).append({"name":"reader-config","mountPath":"/run/piper","readOnly":True})
            if name == "eagle-server":
                c["env"].append({"name":"EAGLESRE_URL","value":"http://eaglesre:8090"})
    if kind == "Service" and name == "forgejo":
        doc["spec"]["ports"].append({"name":"operator-https","port":"PORTNUM","targetPort":"https"})
    if kind == "NetworkPolicy":
        for rule in doc["spec"].get("ingress", []):
            for peer in rule.get("from", []):
                if peer.get("namespaceSelector", {}).get("matchLabels", {}).get("kubernetes.io/metadata.name") == "ingress-nginx":
                    peer["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"] = "kube-system"
                    peer["podSelector"] = {"matchLabels":{"app.kubernetes.io/name":"traefik"}}
        if name == "eagle-api-and-broker":
            doc["spec"]["ingress"][1]["from"].append({"podSelector":{"matchLabels":{"app":"eaglesre"}}})
    if name == "eagle-config":
        doc["data"].update(EAGLE_PUBLIC_URL="https://DOMAINPLACE:PORTNUM", FORGEJO_PUBLIC_URL="https://git.DOMAINPLACE:PORTNUM/",
            EAGLE_PIPELINE_GIT_URL="https://git.DOMAINPLACE:PORTNUM/obstack/pipeline.git",
            PIPER_NAMESPACE="default", PIPER_DATABASES="default=public", EAGLE_BOOTSTRAP_TENANT="default",
            PIPER_GREPTIME_URL="http://greptime:4000", EAGLE_EGRESS_ALLOW_CIDRS="GITSERVICE/32")
    if name == "obstack-auth-config":
        doc["data"].update(OBSTACK_AUTH_PUBLIC_URL="https://DOMAINPLACE:PORTNUM", OBSTACK_AUTH_HOST_PUBLIC_URL="https://DOMAINPLACE:PORTNUM",OBSTACK_AUTH_EGRESS_ALLOW_CIDRS="GITSERVICE/32")
    raw = yaml.safe_dump(doc, sort_keys=False, width=120)
    raw = raw.replace("{{","{{ `{{` }}").replace("NSPLACE","{{ .Release.Namespace }}").replace("PORTNUM","{{ .Values.port }}").replace("DOMAINPLACE","{{ .Values.domain }}").replace("GITSERVICE","{{ .Values.gitServiceIP }}").replace("${STAGING_CONSOLE_ORIGIN}","https://{{ .Values.domain }}:{{ .Values.port }}")
    for key in images.values():
        raw = raw.replace("IMAGEPLACE"+key, "{{ .Values.images."+key+" | quote }}")
    if phase:
        raw = "{{- if ge (int .Values.phase) "+str(phase)+" }}\n"+raw+"{{- end }}\n"
    (chart/"templates"/f"{kind.lower()}-{name}.yaml").write_text(raw)
