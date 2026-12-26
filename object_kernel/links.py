"""Validate reporting edges and update their inverse indexes in one write."""
from .rules import require


def update_links(objects, ref, patch):
    source = objects[ref]
    if "destination" in patch:
        channel = objects.get(patch["destination"])
        require(source["type"] == "Workspace" and channel and channel["type"] == "Channel"
                and channel["fields"].get("name") != "system", "Choose a writable channel")
        source["relations"]["destination"] = patch["destination"]
        patch = {k: v for k, v in patch.items() if k != "destination"}
    if "reportsTo" not in patch:
        return {}, patch
    require(source["type"] in ("Group", "Member"), "Invalid reporting source")
    links = source["relations"]
    target = patch["reportsTo"]
    previous = links["reportsTo"]
    seen = {ref}
    parent = target
    while parent is not None:
        require(parent in objects and parent not in seen, "Missing manager or reporting cycle")
        obj = objects[parent]
        require(obj["type"] in ("Group", "Member", "HumanManager")
                and obj["relations"]["team"] == links["team"], "Manager outside team")
        seen.add(parent)
        parent = obj["relations"].get("reportsTo")
    require(target is not None and target != previous, "Choose a new manager")
    writes = {}
    for key in (previous, target):
        manager = objects[key]
        relations = manager["relations"]
        indexes = ["directReports"]
        if manager["type"] == "Group" and source["type"] == "Member":
            indexes.append("members")
        for index in indexes:
            if key == previous:
                relations[index].remove(ref)
            else:
                relations[index].append(ref)
        writes[key] = dict(manager, revision=manager["revision"] + 1)
    links["reportsTo"] = target
    return writes, {k: v for k, v in patch.items() if k != "reportsTo"}
