"""Read-only Inspector snapshot of the shared Team Builder directory."""
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote

from .profile import _fields, _read


def load_directory(teams_path):
    directory = _read(Path(teams_path), {})
    objects = {}

    def add(kind, owner, key, fields=None, **relations):
        prefix = owner.partition(":")[2] + "/" if owner else ""
        ident = prefix + quote(str(key), safe="")
        ref = kind + ":" + ident
        if ref in objects:
            raise ValueError("Duplicate " + kind)
        objects[ref] = {"type": kind, "id": ident, "revision": 1,
                            "fields": fields or {}, "relations": relations}
        return ref

    def links(ref):
        return objects[ref]["relations"]

    def collection(owner, kind):
        ref = add(kind, owner, kind.lower(), items=[])
        links(owner)[kind.lower()] = ref
        return links(ref)["items"]

    teams = add("Teams", "", "directory", items=[])
    agents = collection(teams, "Agents")
    by_name = {}

    def agent_for(name):
        if name not in by_name:
            row = directory.get("agents", {}).get(name, {})
            fields = dict(name=name, **_fields(row, "ai", "model", "effort", "status"))
            ref = add("Agent", links(teams)["agents"], row.get("id", name),
                      fields, memberships=[], sessions=[])
            by_name[name] = ref
            agents.append(ref)
        return by_name[name]

    for name in directory.get("agents", {}):
        agent_for(name)

    for name, team in directory.get("teams", {}).items():
        scope = team.get("profileId") or team.get("id") or "team-" + sha256(name.encode()).hexdigest()[:20]
        root = add("Team", teams, scope, {"name": name})
        links(teams)["items"].append(root)
        groups = collection(root, "Groups")
        members = collection(root, "Members")
        human = add("HumanManager", root, "human", team=root, directReports=[])
        links(root)["humanManager"] = human
        chart = {}
        units = team.get("groups", {})
        rows = team.get("members", {})
        for label, row in units.items():
            group = add("Group", root, row.get("id", label), {"name": label},
                        team=root, members=[], directReports=[])
            groups.append(group)
            chart[label] = group

        for person in dict.fromkeys([*team.get("order", []), *rows]):
            if person not in rows:
                continue
            agent = agent_for(person)
            key = team.get("paneIds", {}).get(person, person)
            fields = dict(name=person, **_fields(rows[person], "jobTitle", "instructionSource"))
            member = add("Member", root, key, fields, team=root, agent=agent, directReports=[])
            members.append(member)
            chart[person] = member
            links(agent)["memberships"].append(member)
            links(member)["template"] = add("PaneTemplate", root, key, member=member)

        for label, row in {**units, **rows}.items():
            manager = chart.get(row.get("reportsTo"), human)
            child = chart[label]
            links(child)["reportsTo"] = manager
            links(manager)["directReports"].append(child)
            if manager in groups and child in members:
                links(manager)["members"].append(child)
    return objects
