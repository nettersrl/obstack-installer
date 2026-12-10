import re

from .bootstrap import API, wait_for
from .cluster import run, save


def publish(c, api, repo):
    env = next(
        (
            e
            for e in api.call("/api/script-environments")
            if e["name"] == "installation"
        ),
        None,
    )
    if not env:
        env = api.call(
            "/api/script-environments",
            {
                "name": "installation",
                "notify_policy": "capture",
                "sink_policy": "capture",
            },
        )
    mapping = {}
    for script in api.call("/api/scripts"):
        if script["repo_id"] != repo:
            continue
        path = "/api/scripts/" + script["id"]

        def built(path=path, script=script):
            versions = api.call(path + "/versions")
            if versions and versions[0]["build_status"] == "failed":
                raise RuntimeError(
                    f"Build failed for {script['slug']} ({versions[0]['build_id']})"
                )
            return (
                versions[0]
                if versions and versions[0]["build_status"] == "succeeded"
                else None
            )

        version = wait_for(script["slug"] + " build", built, 300)
        current = next(
            (
                d
                for d in api.call(path + "/deployments")
                if d["environment_id"] == env["id"]
            ),
            None,
        )
        # These optional blueprints assume an operator-installed proxy access-log feed.
        if script["slug"] in {"console-proxy-errors", "console-proxy-log-availability"}:
            continue
        if not current or current["version_id"] != version["id"]:
            current = api.call(
                path + "/deployments",
                {"environment_id": env["id"], "version_id": version["id"]},
            )
        target = "/api/script-deployments/" + current["id"]
        if not current["enabled"]:
            api.call(target + "/enabled", {"enabled": True})
        triggers = api.call(target + "/triggers")
        mapping[script["slug"]] = [t["id"] for t in triggers]
    if "ingest-acceptance" not in mapping:
        raise RuntimeError("Missing installation probe")
    sre = API(api.url + "/sre-api", api.tls)
    sre.headers["Authorization"] = (
        "Bearer " + api.call("/api/sre/session", {})["access_token"]
    )
    path = "/v1/resources/services"
    service = next(
        (
            s
            for s in sre.call(path)["items"]
            if s["data"]["name"] == "Obstack installation"
        ),
        None,
    )
    data = dict(service["data"]) if service else {"name": "Obstack installation"}
    data["source_ids"] = sorted(
        set(data.get("source_ids", [])).union(*mapping.values())
    )
    if not service or data != service["data"]:
        import hashlib
        import json

        sre.headers["Idempotency-Key"] = hashlib.sha256(
            json.dumps(data, sort_keys=True).encode()
        ).hexdigest()
        sre.call(
            path,
            {
                "data": data,
                **(
                    {"id": service["id"], "version": service["version"]}
                    if service
                    else {}
                ),
            },
        )
    save(c.state / "trigger-ids.json", mapping)

    def live():
        pipelines = api.call("/api/ingest-pipelines")
        pipe = next(x for x in pipelines if x["name"] == "main")
        if pipe["publication_status"] == "uncertain":
            raise RuntimeError("Inspect the pending Git publication before resuming")
        pod = c.get("pod", "eagle-pipeline-0")
        if (
            not pod
            or pipe["status"] != "live"
            or pipe["publication_status"] != "succeeded"
        ):
            return False
        if not any(
            i["id"] == pod["metadata"]["uid"]
            and not i["retired_at"]
            and i["active_lua_rev"] == pipe["expected_lua_rev"]
            and i["active_vrl_rev"] == pipe["expected_vrl_rev"]
            for i in pipe["instances"]
        ):
            return False
        # A previous (empty) publication may still be live when a new trigger is enabled.
        # Read the rules mounted by the same Vector instance and match its reported revision.
        source = run(
            [
                *c.kn,
                "exec",
                "pod/eagle-pipeline-0",
                "-c",
                "trigger-vector",
                "--",
                "cat",
                "/live/rules/rules.lua",
            ]
        )
        source = re.sub(r"\\(\d{3})", lambda m: chr(int(m.group(1))), source)
        return 'rev="' + pipe["expected_lua_rev"] + '"' in source and all(
            'id="' + trigger + '"' in source for trigger in mapping["ingest-acceptance"]
        )

    wait_for("active Vector rules", live, 180)
