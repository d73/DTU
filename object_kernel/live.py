"""Inspector for an authenticated host. No demo store or user-supplied paths."""
import hashlib
import json
from pathlib import Path
from urllib.parse import unquote

from .directory import load_directory
from .packages import DEFAULT, REVIEW
from .profile import load_profile
from .rules import plan, reactions, relevant, require

BASE = [r for r in DEFAULT if r["type"] == "Job" and r["action"] == "complete"]
SUPPORTED = BASE + REVIEW


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]


def label(ref, obj):
    f = obj["fields"]
    name = f.get("name") or f.get("workspace") or f.get("title")
    if obj["type"] == "Job":
        return f'Job #{f["id"]} · {name}'
    if obj["type"] == "Message":
        return f'Message #{f.get("id", "?")} · {f.get("sender", "")}'
    return name or ref


def locate(objects, target):
    kind, key = target.get("kind"), target.get("id")
    candidates = []
    for ref, obj in objects.items():
        if obj["type"] != kind:
            continue
        fields, links = obj["fields"], obj["relations"]
        if key not in (str(fields.get("id", "")), fields.get("name"), fields.get("workspace"),
                       unquote(obj["id"].split("/")[-1])):
            continue
        if kind in ("Member", "Group") and target.get("team"):
            team = objects.get(links.get("team"))
            if not team or team["fields"]["name"] != target["team"]:
                continue
        if kind == "Message":
            owner = objects[links["owner"]]
            if target.get("job"):
                job = owner["relations"].get("job")
                if not job or str(objects[job]["fields"]["id"]) != target["job"]:
                    continue
            elif owner["type"] != "Channel" or owner["fields"]["name"] != target.get("channel"):
                continue
        candidates.append(ref)
    if kind == "Pane":
        candidates = [r for r in candidates if "/saved/" in r] or candidates
    require(len(candidates) == 1, "Select the object in the explorer to disambiguate this reference")
    return {"ref": candidates[0]}


def dispatch(profile_dir, teams_path, operation, data, *, host, jobs=None, actor=None, presence=None):
    """Host middleware authenticates before calling. Never accept a principal from JSON."""
    require(host in ("builder", "termgrid", "aichat"), "Unknown host")
    require(isinstance(data, dict), "Expected a JSON object")
    if host == "aichat":
        require(jobs is not None and isinstance(actor, str) and actor.strip(), "Operator required")
    try:
        if host == "builder":
            objects = load_directory(teams_path)
        else:
            require(profile_dir is not None, "No active profile")
            objects = load_profile(Path(profile_dir), teams_path, metadata_only=True)
    except (KeyError, TypeError, OSError, ValueError, AttributeError) as exc:
        raise ValueError("Profile snapshot unavailable. Refresh after the current save.") from exc

    if operation == "list":
        return [{"ref": ref, "label": label(ref, obj)} for ref, obj in objects.items()]
    if operation == "locate":
        return locate(objects, data)
    ref = data.get("ref")
    require(isinstance(ref, str) and ref in objects, "Object unavailable. Refresh the explorer.")
    obj = objects[ref]
    fields = obj["fields"]
    links = obj["relations"]
    if obj["type"] == "Workspace":
        fields["connected"] = (presence or {}).get(unquote(obj["id"].split("/")[-1]))
    history, actions, rules = [], [], []
    channel, enabled, writable = None, False, False
    if obj["type"] == "Job":
        channel = objects[links["channel"]]["fields"]["name"]
        history = [objects[k]["fields"] for k in links["lifecycleEvents"]]
        writable = host == "aichat" and channel.casefold() != "system"
        if writable:
            current = jobs.get(fields["id"])
            require(current and str(current["uid"]) == unquote(obj["id"].split("/")[-1])
                    and current["channel"] == channel and
                    current["lifecycle"]["version"] == fields["lifecycleVersion"],
                    "Job changed. Refresh before continuing.")
            enabled = jobs.inspector_review_enabled(channel)
            rules = SUPPORTED if enabled or fields.get("stage") == "Review" else BASE
    revision = int(fingerprint(obj)[:12], 16)
    version = fingerprint([ref, revision, enabled, rules])
    ctx = {"old": fields, "actor": actor, "owner": actor, "input": {}}
    if operation == "dump":
        for r in rules:
            if r["phase"] != "action":
                continue
            reason = None
            try:
                plan(rules, r["action"], ctx)
                if r["action"] == "approve":
                    require(actor.strip().casefold() != fields["authorId"].strip().casefold(),
                            "Approval requires a different reviewer")
            except ValueError as exc:
                reason = str(exc)
            actions.append({"name": r["action"], "allowed": not reason, "blockedReason": reason,
                            "inputSchema": {"type": "object", "properties": {}}})
        definition = {"rules": rules, "version": version, "schema": {"properties": {
            k: {"type": type(v).__name__, "origin": host} for k, v in fields.items()}},
            "view": {"host": host}, "origins": {"rules": {
                r["id"]: "Shipped" if r in BASE else channel for r in rules}}}
        return dict(obj, revision=revision, actions=actions, definition=definition, history=history,
                    live={"host": host, "channel": channel, "review": enabled})
    require(writable, "This object is read-only in this host")
    if operation == "examples":
        return {"rules": BASE if enabled else SUPPORTED}
    require(data.get("version") == version, "Stale preview. Refresh and preview again.")
    if operation == "activate":
        proposed = data.get("rules")
        require(proposed == (BASE if enabled else SUPPORTED), "Only the channel Review policy is supported")
        require(fields["state"] == "Active" and fields["stage"] != "Review", "Preview an active Job")
        require(data.get("preview") == fingerprint([version, proposed, actor]), "Preview the change first")
        jobs.inspector_review(channel, not enabled, actor,
                              expected=(current["uid"], fields["lifecycleVersion"], enabled))
        return dispatch(profile_dir, teams_path, "dump", {"ref": ref}, host=host, jobs=jobs, actor=actor)

    require(operation in ("preview", "invoke") and data.get("revision") == revision, "Refresh this object")
    action = data.get("action")
    require(action in ("complete", "approve", "reject") and data.get("input") == {}, "Unsupported action")
    dry = operation == "preview"
    require(dry or "rules" not in data, "Activate the draft before executing")
    candidate = relevant(data.get("rules", rules), "Job")
    partial = dry and action == "complete" and fields["state"] == "Closed"
    if partial:
        require(fields.get("outcome") in ("completed", None), "Not a completed Job")
        ctx["old"] = dict(fields, state="Active", stage=None, outcome=None)
    result = {"request": data, "partial": partial, "recorded": fields if partial else None,
                  "reason": "Missing historical inputs" if partial else "", "effects": [], "changes": {}}
    try:
        patch, trace = plan(candidate, action, ctx)
        if action == "approve":
            require(actor.strip().casefold() != fields["authorId"].strip().casefold(),
                    "Approval requires a different reviewer")
        ctx["new"] = {**ctx["old"], **patch}
        effects = reactions(objects, ref, candidate, action, ctx)
        result.update(before=trace, changes=patch, effects=effects)
    except (ValueError, TypeError, KeyError) as exc:
        if not dry:
            raise ValueError("Action unavailable. Refresh the Job.") from exc
        return dict(result, before=[{"decision": "DENY"}], reason=str(exc))
    if dry:
        if ("rules" in data and candidate == (BASE if enabled else SUPPORTED) and
                not partial and action == "complete" and fields["stage"] != "Review"):
            result["preview"] = fingerprint([version, candidate, actor])
        return result
    uid = current["uid"]
    expected = fields["lifecycleVersion"]
    if action == "complete":
        request = data.get("requestId")
        require(isinstance(request, str) and 0 < len(request) <= 128, "Missing request id")
        updated = jobs.transition_job(fields["id"], "complete", actor=actor, actor_kind="human",
                                      expected_uid=uid, expected_version=expected,
                                      operation_id="inspector-" + request, expected_scope={"channel": channel},
                                      expected_review=enabled)
    else:
        updated = jobs.inspector_decide(fields["id"], action == "approve", actor, uid, expected)
    require(updated is not None, "Job changed. Refresh and try again.")
    return result
