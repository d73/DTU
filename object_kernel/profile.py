"""Read copied TermGrid and aiChat records without importing either application."""
import json
import re
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote


def _read(path, default):
    if not path.exists():
        return default
    raw = path.read_text(encoding="utf-8-sig")
    if path.suffix == ".jsonc":
        raw = re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/',
                     lambda m: m[1] or " ", raw, flags=re.DOTALL)
    return json.loads(raw)


def _fields(row, *names):
    return {k: row[k] for k in names if isinstance(row.get(k), (str, int, float))}


def load_profile(profile_dir, teams_path, *, metadata_only=False):
    root = Path(profile_dir)
    grid = root / "TermGrid"
    data = root / "aiChat/data"
    start = _read(grid / "start.jsonc", {})
    saved = _read(grid / "layout-session.json", {})
    directory = _read(Path(teams_path), {})
    name = root.name.split(" [")[0]
    scope = start.get("profile") or root.name
    objects = {}

    def add(kind, owner, key, fields=None, **links):
        ident = (owner.partition(":")[2] + "/" if owner else "") + quote(str(key), safe="")
        ref = kind + ":" + ident
        if ref in objects:
            raise ValueError("Duplicate " + kind)
        objects[ref] = {"type": kind, "id": ident, "revision": 1,
                            "fields": fields or {}, "relations": links}
        return ref

    def links(ref):
        return objects[ref]["relations"]

    def collection(kind, owner):
        ref = add(kind, owner, kind, items=[])
        links(owner)[kind.lower()] = ref
        return links(ref)["items"]

    profile = add("Profile", "", scope, {"name": name})
    teams = add("Teams", profile, "directory", items=[])
    agents = add("Agents", profile, "agents", items=[])
    links(profile).update(teams=teams, agents=agents)
    roster = directory.get("teams", {})
    team_name = next((k for k, v in roster.items() if v.get("id") == scope
                      or "team-" + sha256(k.encode()).hexdigest()[:20] == scope),
                     name if name in roster else scope)
    team = roster.get(team_name, {})
    team_ref = add("Team", teams, scope, dict(name=team_name, **_fields(team, "agreement")),
                   profile=profile)
    links(teams)["items"].append(team_ref)
    links(profile)["team"] = team_ref
    groups = collection("Groups", team_ref)
    members = collection("Members", team_ref)
    human = add("HumanManager", team_ref, "human", directReports=[], team=team_ref)
    chart = {}
    templates = {}
    by_agent = {}
    for group, row in team.get("groups", {}).items():
        ref = add("Group", team_ref, row.get("id", group), {"name": group},
                  members=[], directReports=[], team=team_ref)
        groups.append(ref)
        chart[group] = ref
    rows = team.get("members", {})
    for person in dict.fromkeys([*team.get("order", []), *rows]):
        if person not in rows:
            continue
        row = rows[person]
        entry = directory.get("agents", {}).get(person, {})
        agent = add("Agent", agents, entry.get("id", person), {"name": person},
                    memberships=[], sessions=[])
        by_agent[person] = agent
        links(agents)["items"].append(agent)
        key = team.get("paneIds", {}).get(person, person)
        member = add("Member", team_ref, key, dict(name=person, **_fields(
            row, "jobTitle", "responsibilities", "instructionSource")),
            agent=agent, team=team_ref, directReports=[])
        members.append(member)
        chart[person] = member
        links(agent)["memberships"].append(member)
        templates[key] = add("PaneTemplate", profile, key, member=member)
        links(member)["template"] = templates[key]
    for label, row in {**team.get("groups", {}), **rows}.items():
        manager = chart.get(row.get("reportsTo"), human)
        child = chart[label]
        links(child)["reportsTo"] = manager
        links(manager)["directReports"].append(child)
        if manager in groups and child in members:
            links(manager)["members"].append(child)

    chat = add("Chat", profile, "chat")
    links(profile)["chat"] = chat
    channels = collection("Channels", chat)
    index = {}
    message_refs = {}

    def channel(label):
        if label not in index:
            ref = add("Channel", chat, label, {"name": label})
            index[label] = ref
            channels.append(ref)
            collection("Jobs", ref)
            collection("Messages", ref)
        return index[label]

    def decision(source, row):
        row = row.get("metadata") or row
        choices = row.get("choices")
        if isinstance(choices, list) and choices:
            fields = _fields(row, "resolved", "chosen", "resolution")
            fields["choices"] = [c for c in choices if isinstance(c, str)]
            links(source)["decision"] = add("Decision", source, "vote", fields, source=source)

    def messages(owner, rows):
        items = links(links(owner)["messages"])["items"]
        local = {}
        for row in rows:
            ref = add("Message", owner, row.get("uid") or row["id"],
                      _fields(row, "id", "sender", "time", "type"), attachments=[])
            if not metadata_only:
                objects[ref]["fields"].update(_fields(row, "text"))
            items.append(ref)
            local[row["id"]] = ref
            message_refs[owner, row["id"]] = ref
            links(ref)["owner"] = owner
            decision(ref, row)
            for i, attachment in enumerate(row.get("attachments") or []):
                fields = _fields(attachment, "mime", "size") if isinstance(attachment, dict) else {}
                links(ref)["attachments"].append(add("Attachment", ref, i, fields))
        for row, ref in zip(rows, items):
            parent = local.get(row.get("reply_to"))
            if parent:
                links(ref)["reply"] = add("Reply", ref, "reply", parent=parent)

    log = data / "messages.jsonl"
    grouped = {}
    if log.exists():
        for line in log.read_text(encoding="utf-8-sig").splitlines():
            if line.strip():
                row = json.loads(line)
                grouped.setdefault(row.get("channel", "general"), []).append(row)
    for label, rows in grouped.items():
        messages(channel(label), rows)

    states = {"open": "Todo", "done": "Active", "archived": "Closed",
              "core.todo": "Todo", "core.active": "Active", "core.closed": "Closed"}
    jobs = {}
    dependencies = []
    for row in _read(data / "jobs.json", []):
        ch = channel(row.get("channel", "general"))
        life = row.get("lifecycle") or {}
        waiting = row.get("waiting_on")
        fields = {"state": states[life.get("core_id") or row.get("status", "open")],
                      "authorId": row.get("created_by"), "waitingOn": waiting,
                      "assignee": row.get("assignee"), "title": row.get("title", ""),
                      "stage": life.get("stage_id"), "outcome": life.get("close_outcome"),
                      "lifecycleVersion": life.get("version", 0),
                      "workRevision": row.get("work_revision", 1), "id": row["id"]}
        review = row.get("review")
        if isinstance(review, dict) and review.get("stage") == "Review":
            fields.update(_fields(review, "stage", "authorId", "reviewRevision", "workRevision"))
        job = add("Job", profile, row.get("uid") or row["id"], fields,
                  channel=ch, lifecycleEvents=[])
        links(links(ch)["jobs"])["items"].append(job)
        jobs[row["id"]] = job
        thread = add("Thread", job, "thread", job=job)
        links(job)["thread"] = thread
        collection("Messages", thread)
        messages(thread, row.get("messages", []))
        decision(job, row)
        assignment = row.get("assignment")
        if assignment:
            links(job)["assignment"] = add("Assignment", job, assignment["assignment_id"],
                                           _fields(assignment, "assignee_name", "state", "assigned_by"))
        target = row.get("_wait_target") or row.get("wait_target")
        if target or waiting:
            info = (_fields(target, "kind", "job_id", "job_uid", "name")
                    if isinstance(target, dict) else {"kind": "person", "name": waiting})
            links(job)["waitTarget"] = add("WaitTarget", job, "wait", info)
            if info.get("kind") == "job":
                dependencies.append((links(job)["waitTarget"], info.get("job_id")))
        for i, event in enumerate(row.get("lifecycle_events", [])):
            fields = _fields(event, "event", "actor_name", "time")
            fields["replay"] = "partial"
            for step in ("before", "after"):
                fields[step] = _fields(event.get(step) or {}, "core_id", "stage_id",
                                       "close_outcome", "version")
            links(job)["lifecycleEvents"].append(add("LifecycleEvent", job, i, fields))
    for target, number in dependencies:
        if number in jobs:
            links(target)["job"] = jobs[number]
    links(chat)["rules"] = [add("RuleProposal" if row.get("status") == "pending" else "WorkingRule",
                                chat, row.get("uid") or row["id"],
                                _fields(row, "text", "status", "author"))
                            for row in _read(data / "rules.json", {}).get("rules", [])]

    receipts = []
    for i, row in enumerate(_read(data / "mention_receipts.json", [])):
        owner = index.get(row.get("channel"))
        if row.get("job_id"):
            job = jobs.get(row["job_id"])
            owner = links(job)["thread"] if job else None
        message = message_refs.get((owner, row.get("message")))
        fields = _fields(row, "sent", "pending", "delivered", "seen", "replied")
        receipt = add("MentionReceipt", chat, i, fields)
        receipts.append(receipt)
        if message:
            links(receipt)["message"] = message
            links(message).setdefault("receipts", []).append(receipt)
    links(chat)["receipts"] = receipts
    inbox = _read(data / "messages.jsonl.inbox.json", [])
    links(chat)["inbox"] = add("Inbox", chat, "inbox", {"count": len(inbox)})
    links(profile)["themes"] = [add("ThemePack", profile, path.stem, {"name": path.stem})
                                 for path in sorted((data / "theme-packs").glob("*.css"))]
    config = _read(grid / "config.jsonc", {})
    for key, template in config.get("pane_templates", {}).items():
        if key in templates:
            public = objects[templates[key]]["fields"]
            public.update(_fields(template, "template_type", "readyAfter"))
            public["hasArguments"] = bool(template.get("argsAppend"))
    workspaces = collection("Workspaces", profile)
    spaces = {}
    for source, snapshot in (("launch", start), ("saved", saved)):
        for row in snapshot.get("workspaces", []):
            key = row["id"]
            if key not in spaces:
                kind = "web" if "url" in row or row.get("type") == "web" else "terminal"
                ws = add("Workspace", profile, key, dict(kind=kind, connected=None, **_fields(row, "workspace")), sessions=[])
                spaces[key] = ws
                workspaces.append(ws)
                if kind == "web":
                    links(ws)["webView"] = add("WebView", ws, "view")
            ws = spaces[key]
            if row.get("destination"):
                links(ws)["destination"] = channel(row["destination"])
            layout = add("Layout", ws, source, {"source": source}, panes=[])
            links(ws)[source] = layout
            for pane in row.get("panes", []):
                template = pane.get("template")
                if template not in templates:
                    templates[template] = add("PaneTemplate", profile, template)
                placement = add("Pane", layout, pane["id"], _fields(pane, "name", "job_title", "x", "y", "w", "h"),
                                template=templates[template], layout=layout, workspace=ws)
                links(layout)["panes"].append(placement)
    for key, ws in spaces.items():
        sessions = saved.get("sessions", {}).get(key)
        if sessions is None:
            continue
        active = set()
        for session in sessions:
            agent = by_agent.get(session.get("agent"))
            if agent and session.get("active") is True:
                ref = add("Session", ws, session["id"], workspace=ws, agent=agent)
                links(ws)["sessions"].append(ref)
                links(agent)["sessions"].append(ref)
                active.add(agent)
        objects[ws]["fields"]["connected"] = len(active)
    return objects
