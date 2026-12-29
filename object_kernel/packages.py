"""Shipped definitions and optional examples. No callbacks into the host."""


def action(name, patch, when=None, inputs=None, kind="Job"):
    return {"id": kind + "-" + name, "type": kind, "action": name, "phase": "action",
                "set": patch, "when": when or [], "inputs": inputs or {}}


ACTIVE = [["$old.state", "eq", "Active"]]
OPEN = [["$old.state", "ne", "Closed"]]
READY = [["$old.stage", "ne", "Review"]]
DEFAULT = [
    action("reportTo", {"reportsTo": "$input.manager"}, inputs={"manager": "string"}, kind="Member"),
    action("reportTo", {"reportsTo": "$input.manager"}, inputs={"manager": "string"}, kind="Group"),
    action("assign", {"assignee": "$input.agent", "state": "Todo"}, OPEN + READY,
           {"agent": "string"}),
    action("accept", {"state": "Active"}, [["$old.state", "eq", "Todo"],
                                             ["$old.assignee", "eq", "$actor"]]),
    action("decline", {"assignee": None}, [["$old.state", "eq", "Todo"],
                                            ["$old.assignee", "eq", "$actor"]]),
    action("wait", {"waitingOn": "$input.person"}, ACTIVE, {"person": "string"}),
    action("clearWait", {"waitingOn": None}, ACTIVE),
    action("complete", {"state": "Closed", "stage": None, "outcome": "completed"}, ACTIVE),
    action("cancel", {"state": "Closed", "stage": None, "outcome": "cancelled"}, OPEN),
    action("reopen", {"state": "Active", "outcome": None}, [["$old.state", "eq", "Closed"]]),
    action("edit", {"title": "$input.title", "stage": None, "reviewRevision": None},
           OPEN, {"title": "string"}),
    action("presence", {"connected": "$input.connected"}, inputs={"connected": "integer"},
           kind="Workspace"),
    action("route", {"destination": "$input.channel"}, inputs={"channel": "string"}, kind="Workspace"),
]
REVIEWING = ACTIVE + [["$old.stage", "eq", "Review"]]
REVIEW = [
    {"id": "review", "type": "Job", "action": "complete", "phase": "before", "when": READY,
         "set": {"stage": "Review", "reviewRevision": "$old.workRevision"}},
    {"id": "pending", "type": "Job", "action": "complete", "phase": "before", "when": REVIEWING,
         "deny": "Already awaiting review"},
    {"id": "request", "type": "Job", "action": "complete", "phase": "after",
         "when": [["$new.stage", "eq", "Review"]], "post": ["thread"],
         "text": "Please review this revision before completion."},
    action("approve", {"state": "Closed", "stage": None, "outcome": "completed"},
           REVIEWING + [["$old.authorId", "ne", None], ["$old.authorId", "ne", "$actor"],
                        ["$old.reviewRevision", "eq", "$old.workRevision"]]),
    action("reject", {"stage": None, "reviewRevision": None}, REVIEWING),
]
HANDOFF = [
    {"id": "handoff", "type": "Workspace", "action": "presence", "phase": "after",
         "when": [["$old.connected", "gt", 0], ["$new.connected", "eq", 0]],
         "post": ["destination", "messages"], "select": ["destination", "jobs", "items"],
         "filter": [["$item.state", "ne", "Closed"], ["$item.waitingOn", "eq", "$owner"]],
         "text": "Open work waiting for you:"}
]


def demo():
    objects = {}

    def add(ref, fields=None, **relations):
        kind, key = ref.split(":", 1)
        objects[ref] = {"type": kind, "id": key, "revision": 1, "fields": fields or {}, "relations": relations}

    add("Team:demo", {"name": "Example"}, groups=["Group:leads"], members=["Member:author"],
        profile="Profile:demo")
    add("HumanManager:owner", team="Team:demo", directReports=["Group:leads"])
    add("Group:leads", {"name": "Leads"}, directReports=["Member:author"], members=["Member:author"],
        team="Team:demo", reportsTo="HumanManager:owner")
    add("Member:author", {"jobTitle": "Developer"}, team="Team:demo", directReports=[], agent="Agent:author", reportsTo="Group:leads")
    add("Agent:author", {"name": "Author"}, memberships=["Member:author"])
    add("Profile:demo", workspaces=["Workspace:lead"], channels=["Channel:dtu", "Channel:other"])
    add("Workspace:lead", {"connected": 1}, destination="Channel:dtu", panes=["Pane:worker"])
    add("Pane:worker", template="PaneTemplate:member-6")
    add("PaneTemplate:member-6", member="Member:author")
    for channel, numbers in (("dtu", [112, 110]), ("other", [113])):
        add("Channel:" + channel, jobs="Jobs:" + channel, messages="Messages:" + channel)
        add("Jobs:" + channel, items=[f"Job:{n}" for n in numbers])
        add("Messages:" + channel, items=[])
        for n in numbers:
            ref = f"Job:{n}"
            msg = f"Message:{n}:0"
            add(ref, {"title": f"Example {n}", "state": "Closed" if n == 110 else "Active",
                          "authorId": "author", "assignee": "author", "waitingOn": "owner",
                          "stage": None, "workRevision": 1, "outcome": "completed" if n == 110 else None},
                channel="Channel:" + channel, thread=f"Thread:{n}")
            add(f"Thread:{n}", messages=f"Messages:{n}", job=ref)
            add(f"Messages:{n}", items=[msg])
            add(msg, {"text": "Example thread"}, job=ref)
    return objects
