from .bootstrap import API,wait_for
from .cluster import save


def publish(c,api,repo):
    env=next((e for e in api.call("/api/script-environments") if e["name"]=="installation"),None)
    if not env:
        env=api.call("/api/script-environments",{"name":"installation","notify_policy":"capture","sink_policy":"capture"})
    mapping={}
    for script in api.call("/api/scripts"):
        if script["repo_id"]!=repo: continue
        path="/api/scripts/"+script["id"]
        def built():
            versions=api.call(path+"/versions")
            if versions and versions[0]["build_status"]=="failed":
                raise RuntimeError(f"Build failed for {script['slug']} ({versions[0]['build_id']})")
            return versions[0] if versions and versions[0]["build_status"]=="succeeded" else None
        version=wait_for(script["slug"]+" build",built,300)
        current=next((d for d in api.call(path+"/deployments") if d["environment_id"]==env["id"]),None)
        if not current or current["version_id"]!=version["id"]:
            current=api.call(path+"/deployments",{"environment_id":env["id"],"version_id":version["id"]})
        target="/api/script-deployments/"+current["id"]
        if not current["enabled"]: api.call(target+"/enabled",{"enabled":True})
        triggers=api.call(target+"/triggers")
        mapping[script["slug"]]=[t["id"] for t in triggers]
    if "ingest-acceptance" not in mapping: raise RuntimeError("Missing installation probe")
    sre=API(api.url+"/sre-api",api.tls)
    sre.headers["Authorization"]="Bearer "+api.call("/api/sre/session",{})["access_token"]
    path="/v1/resources/services"
    service=next((s for s in sre.call(path)["items"] if s["data"]["name"]=="Obstack installation"),None)
    data=dict(service["data"]) if service else {"name":"Obstack installation"}
    data["source_ids"]=sorted(set(data.get("source_ids",[])).union(*mapping.values()))
    if not service or data!=service["data"]:
        import hashlib, json
        sre.headers["Idempotency-Key"]=hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
        sre.call(path,{"data":data,**({"id":service["id"],"version":service["version"]} if service else {})})
    save(c.state/"trigger-ids.json",mapping)
