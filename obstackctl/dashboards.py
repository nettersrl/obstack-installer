"""Create the console's dashboard presets on a new installation."""

import json

from .cluster import ASSETS


def publish(api):
    """One dashboard per preset, by name. Existing dashboards are never changed."""
    presets = json.loads((ASSETS / "blueprints/dashboards.json").read_text())
    existing = {d["name"] for d in api.call("/api/dashboards")}
    for preset in presets:
        document = preset["document"]
        if document["name"] not in existing:
            api.call("/api/dashboards", document)
