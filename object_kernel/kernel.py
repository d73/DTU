"""Single-profile proof host. Callers bind a principal outside the request."""
from collections import deque
from time import monotonic

from .definitions import Definitions
from .links import update_links
from .rules import plan, reactions, relevant, require, validate
from .store import Store


class Kernel:
    def __init__(self, db, objects, shipped, owner="owner"):
        self.store = Store(db)
        self.defs = Definitions(db)
        self.db = db
        self.owner = owner
        self.post_grant = True
        self.recent = deque()
        with db:
            db.execute("BEGIN IMMEDIATE")
            self.store.seed(objects)
            baseline = self.defs.resolve(["Shipped"])
            if not baseline["rules"]:
                self.defs.save(["Shipped"], "Shipped", baseline["version"], validate(shipped))
        self.deliver()

    def deliver(self):
        # Outbox targets an isolated message log. Its append is a terminal operation.
        for entry in self.store.pending():
            key, effect = entry["id"], entry["effect"]
            target = effect["target"]
            try:
                with self.db:
                    self.db.execute("BEGIN IMMEDIATE")
                    require(self.post_grant, "Posting disabled")
                    objects = self.store.objects()
                    dest = objects[target]
                    require(dest["type"] in ("Thread", "Messages"), "Invalid destination")
                    relation = "items" if "items" in dest["relations"] else "messages"
                    require(isinstance(dest["relations"].get(relation), list), "Missing messages")
                    uid = "effect-" + str(key)
                    ref = "Message:" + uid
                    expected = {target: dest["revision"], ref: 0}
                    dest["relations"][relation].append(ref)
                    dest["revision"] += 1
                    msg = {"type": "Message", "id": uid, "revision": 1, "relations": {"parent": target},
                               "fields": {"text": effect["text"], "rule": effect["rule"],
                                           "cause": effect["cause"], "version": effect["version"]}}
                    self.store.commit("outbox", uid, expected, {target: dest, ref: msg}, {}, [])
                    self.store.finish(key)
            except (KeyError, ValueError, TypeError):
                self.store.fail(key, "Posting unavailable")

    @staticmethod
    def scopes(ref, obj):
        scope = obj["relations"]["channel"] + "/Job" if obj["type"] == "Job" else ref
        return ["Shipped", "Pack", "User", "Team", scope or ref, "View"]

    def definition(self, ref, obj):
        result = self.defs.resolve(self.scopes(ref, obj))
        result["rules"] = relevant(result["rules"], obj["type"])
        result["origins"]["rules"] = {r["id"]: result["origins"]["rules"][r["id"]]
                                       for r in result["rules"]}
        result["schema"] = {"properties": {k: {"type": type(v).__name__, "origin": "Snapshot"}
                                              for k, v in obj["fields"].items()}}
        return result

    def configure(self, ref, operation, version, rules=None):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            objects = self.store.objects()
            obj = objects[ref]
            scopes = self.scopes(ref, obj)
            scope = scopes[-2]
            args = scopes, scope, version
            if operation == "activate":
                require(all(r["type"] == obj["type"] for r in validate(rules)), "Wrong type")
                actions = [r["action"] for r in rules if r["phase"] == "action" and r.get("enabled", True)]
                require(actions and len(actions) == len(set(actions)), "Missing or ambiguous action")
                require(all(r["action"] in actions for r in rules if r.get("enabled", True)),
                        "Hook has no matching action")
                inherited = self.defs.resolve(scopes[:4])["rules"]
                reserved = {r["id"] for r in inherited if r["type"] != obj["type"]}
                require(not any(r["id"] in reserved for r in rules), "Reserved id")
                # Keep other types on a shared scope intact.
                current = self.defs.resolve([scope])["rules"]
                keep = [r for r in current if r["type"] != obj["type"]]
                missing = [dict(r, enabled=False) for r in inherited
                           if r["type"] == obj["type"] and not any(x["id"] == r["id"] for x in rules)]
                self.defs.save(*args, keep + rules + missing)
            else:
                require(operation in ("undo", "reset"), "Invalid operation")
                getattr(self.defs, operation)(*args)
            result = self.definition(ref, obj)["rules"]
            for key, item in objects.items():
                stage = item["fields"].get("stage")
                if stage and self.scopes(key, item)[-2] == scope:
                    require(any(r["phase"] == "action" and ["$old.stage", "eq", stage] in r.get("when", [])
                                and r.get("set", {}).get("stage", stage) != stage for r in result),
                            "Resolve pending stages before switching definitions")
        return self.dump(ref)

    def dump(self, ref, *, visible=None, actor=None, writable=True):
        objects = self.store.objects()
        require(ref in objects and (visible is None or ref in visible), "Unavailable")
        obj = objects[ref]
        definition = self.definition(ref, obj)
        actions = []
        for r in definition["rules"]:
            if r["phase"] != "action":
                continue
            reason = None
            try:
                require(writable, "Read only")
                if not r.get("inputs"):
                    plan(definition["rules"], r["action"], {"old": obj["fields"], "input": {},
                         "actor": actor or self.owner, "owner": self.owner})
            except ValueError as exc:
                reason = str(exc)
            props = {k: {"type": t} for k, t in r.get("inputs", {}).items()}
            actions.append({"name": r["action"], "allowed": not reason, "blockedReason": reason,
                                "inputSchema": {"type": "object", "properties": props, "required": list(props)}})
        history = []
        if visible is None:
            for event in self.store.history(ref):
                response = self.store.result(event["actor"], event["requestId"]) or {}
                history.append({**event, "action": response.get("request", {}).get("action"), "before": response.get("before"), "version": response.get("version")})
        else:
            # Limited readers receive no free text, action schemas, traces or rule literals.
            obj["fields"] = {k: v for k, v in obj["fields"].items() if k in ("state", "stage")}
            obj["relations"] = {k: [i for i in v if i in visible] if isinstance(v, list) else v
                                for k, v in obj["relations"].items() if isinstance(v, list) or v in visible}
            actions, definition = [], {}
        return dict(obj, actions=actions, history=history, definition=definition)

    def execute(self, data, *, preview, actor=None, grants=None):
        actor = actor or self.owner
        ref, action = data["ref"], data["action"]
        require(actor == self.owner or (grants and (ref, action) in grants and
                    "rules" not in data and "eventId" not in data), "Forbidden")
        require(preview or "rules" not in data, "Activate the draft first")
        key = data.get("requestId")
        with self.db:
            if not preview:
                require(isinstance(key, str) and 0 < len(key) <= 128, "Missing requestId")
                self.db.execute("BEGIN IMMEDIATE")
                previous = self.store.result(actor, key)
                if previous is not None:
                    require(previous["request"] == data, "Request ID reused")
                    return previous
            objects = self.store.objects()
            obj = objects[ref]
            d = self.definition(ref, obj)
            require((data["revision"], data["version"]) == (obj["revision"], d["version"]),
                    "Stale revision or definition")
            rules = relevant(data.get("rules", d["rules"]), obj["type"])
            old = obj["fields"].copy()
            partial, recorded = False, None
            if preview and data.get("eventId") is not None:
                event = next((e for e in self.store.history(ref) if e["eventId"] == data["eventId"]), None)
                require(event and event["old"], "Unknown event")
                prior = self.store.result(event["actor"], event["requestId"])
                require(prior and "request" in prior, "Missing historical inputs")
                old = event["old"]["fields"]
                recorded = event["new"]["fields"]
                actor = event["actor"]
                action = prior["request"]["action"]
                data = dict(data, action=action, input=prior["request"]["input"])
                partial = any(r.get("select") for r in rules)
            elif preview and action == "complete" and old.get("state") == "Closed":
                require(old.get("outcome") in (None, "completed"), "Not a completion")
                recorded = old.copy()
                old.update(state="Active", stage=None, outcome=None)
                partial = True
            ctx = {"old": old, "input": data.get("input", {}), "actor": actor, "owner": self.owner}
            try:
                patch, trace = plan(rules, action, ctx)
            except ValueError as error:
                if not preview:
                    raise
                return {"request": data, "before": [{"decision": "DENY"}], "changes": {}, "effects": [],
                            "partial": partial, "recorded": recorded, "reason": str(error)}
            if obj["type"] == "Workspace" and "connected" in patch:
                require("destination" in obj["relations"] or not any(
                    r["phase"] == "after" and "destination" in r.get("post", []) for r in rules),
                    "Choose the destination with route first")
            if "title" in patch:
                patch["workRevision"] = old.get("workRevision", 0) + 1
            if "connected" in patch:
                require(type(patch["connected"]) is int and patch["connected"] >= 0, "Invalid count")
            linked, fields = update_links(objects, ref, patch)
            ctx["new"] = {**old, **fields}
            effects = reactions(objects, ref, rules, action, ctx)
            for effect in effects:
                effect.update(cause=key, version=d["version"])
                target = objects[effect["target"]]
                if target["type"] == "Thread":
                    effect["target"] = target["relations"]["messages"]
                    target = objects[effect["target"]]
                require(target["type"] == "Messages" and isinstance(target["relations"].get("items"), list),
                        "Invalid post")
            result = {"request": data, "before": trace, "changes": patch, "effects": effects,
                          "version": d["version"], "partial": partial, "recorded": recorded,
                          "reason": "Missing historical inputs" if partial else ""}
            if preview:
                return result
            require(not effects or self.post_grant, "Posting disabled")
            now = monotonic()
            while self.recent and now - self.recent[0] > 60:
                self.recent.popleft()
            require(len(self.recent) < 120, "Rate limit")
            self.recent.append(now)
            changed = dict(obj, revision=obj["revision"] + 1, fields=ctx["new"])
            writes = {ref: changed, **linked}
            self.store.commit(actor, key, {k: v["revision"] - 1 for k, v in writes.items()}, writes, result, effects)
        self.deliver()
        return result
