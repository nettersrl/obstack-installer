"""A local image import belongs only to the same single-node k3s cluster."""

import json
import sys
from types import SimpleNamespace

from obstackctl.cluster import Cluster, run
from obstackctl.settings import load_config

config = load_config(sys.argv[1])
c = Cluster(SimpleNamespace(**{"port": 8843, "cluster_uid": None, **config}))
local = run(
    [
        "sudo",
        "-n",
        "k3s",
        "kubectl",
        "get",
        "ns",
        "kube-system",
        "-o",
        "jsonpath={.metadata.uid}",
    ]
)
nodes = json.loads(run([*c.k, "get", "nodes", "-o", "json"]))["items"]
if (
    c.uid != local
    or len(nodes) != 1
    or nodes[0]["status"]["nodeInfo"]["architecture"] != "amd64"
):
    raise ValueError("Local mode requires this host's single-node amd64 k3s")
