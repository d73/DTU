"""Pure, bounded definition evaluator. No imports or calls from rule documents."""
import json
import operator
import re

OPS = {"eq": operator.eq, "ne": operator.ne, "gt": operator.gt, "lt": operator.lt}
NAME = re.compile(r"[a-zA-Z_][a-zA-Z_0-9-]{0,63}")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def expression(value):
    if isinstance(value, str) and value.startswith("$"):
        path = value[1:].split(".")
        require(path[0] in ("old", "new", "input", "actor", "item", "owner")
                and len(path) <= 2 and all(NAME.fullmatch(k) for k in path), "Invalid path")
    else:
        require(value is None or type(value) in (str, int, bool), "Expected scalar")


def conditions(rows):
    require(isinstance(rows, list) and len(rows) <= 24, "Invalid conditions")
    for row in rows:
        require(isinstance(row, list) and len(row) == 3 and row[1] in OPS, "Invalid predicate")
        expression(row[0])
        expression(row[2])


def validate(rules):
    require(isinstance(rules, list) and len(rules) <= 96 and
            len(json.dumps(rules)) <= 65536, "Definition too large")
    seen = set()
    for rule in rules:
        require(isinstance(rule, dict), "Expected rule")
        for key in ("id", "type", "action"):
            require(NAME.fullmatch(rule.get(key, "")), "Invalid " + key)
        require(rule["id"] not in seen, "Duplicate id")
        seen.add(rule["id"])
        require(rule.get("phase") in ("action", "before", "after"), "Unknown phase")
        keys = {"id", "type", "phase", "action", "when", "enabled"}
        require(type(rule.get("enabled", True)) is bool, "Invalid enabled flag")
        conditions(rule.get("when", []))
        if rule["phase"] == "after":
            keys |= {"post", "text", "select", "filter"}
            for key in ("post", "select"):
                path = rule.get(key, [])
                require(isinstance(path, list) and len(path) <= 5 and
                        all(NAME.fullmatch(k) for k in path), "Invalid relation path")
            require(rule.get("post") and isinstance(rule.get("text"), str), "Expected post")
            conditions(rule.get("filter", []))
        else:
            keys |= {"set", "deny", "inputs"}
            require(("set" in rule) != ("deny" in rule), "Expected set or deny")
            require(isinstance(rule.get("set", {}), dict), "Expected field map")
            for key, value in rule.get("set", {}).items():
                require(NAME.fullmatch(key) and key not in ("authorId", "id", "workRevision"), "Invalid field")
                expression(value)
            require(isinstance(rule.get("inputs", {}), dict) and all(
                NAME.fullmatch(k) and t in ("string", "integer", "boolean")
                for k, t in rule.get("inputs", {}).items()), "Invalid inputs")
        require(not rule.keys() - keys, "Unexpected rule property")
    return rules


def read(value, ctx):
    if not isinstance(value, str) or not value.startswith("$"):
        return value
    node = ctx
    for key in value[1:].split("."):
        require(isinstance(node, dict) and key in node, "Missing required input " + value)
        node = node[key]
    return node


def matches(rule, ctx, key="when"):
    for left, op, right in rule.get(key, []):
        a, b = read(left, ctx), read(right, ctx)
        if op in ("gt", "lt") and (type(a) is not int or type(b) is not int):
            return False
        if op in ("eq", "ne") and type(a) is not type(b):
            if op == "eq":
                return False
            continue
        if not OPS[op](a, b):
            return False
    return True


def relevant(rules, kind):
    return [r for r in validate(rules) if r["type"] == kind and r.get("enabled", True)]


def plan(rules, action, ctx):
    candidates = [r for r in rules if r["action"] == action]
    base = [r for r in candidates if r["phase"] == "action"]
    require(len(base) == 1, "Unknown or ambiguous action")
    default = base[0]
    inputs = default.get("inputs", {})
    require(ctx["input"].keys() == inputs.keys(), "Wrong inputs")
    for k, t in inputs.items():
        value = ctx["input"][k]
        require(type(value) is {"integer": int, "string": str, "boolean": bool}[t]
                and (not isinstance(value, str) or 0 < len(value) <= 512), "Invalid " + k)
    require(matches(default, ctx), "Action preconditions failed")
    hooks = [r for r in candidates if r["phase"] == "before" and matches(r, ctx)]
    for rule in [default] + hooks:
        if "deny" in rule:
            raise ValueError(str(rule["deny"]))
    require(len(hooks) <= 1, "Conflicting replacements")
    chosen = hooks[0] if hooks else default
    patch = {k: read(v, ctx) for k, v in chosen["set"].items()}
    return patch, [{"rule": chosen["id"], "decision": "REPLACE" if hooks else "ALLOW"}]


def follow(objects, ref, path):
    refs = [ref]
    for name in path:
        targets = {}
        for source in refs:
            value = objects[source]["relations"].get(name)
            require(value is not None, "Missing relation " + name)
            for target in value if isinstance(value, list) else [value]:
                require(target in objects, "Unavailable target")
                targets[target] = None
                require(len(targets) <= 1024, "Traversal limit")
        refs = list(targets)
    return refs


def reactions(objects, ref, rules, action, ctx):
    effects = []
    for r in rules:
        if r["phase"] != "after" or r["action"] != action or not matches(r, ctx):
            continue
        targets = follow(objects, ref, r["post"])
        require(len(targets) == 1, "Expected one destination")
        text = r["text"]
        if r.get("select"):
            ids = [i for i in follow(objects, ref, r["select"])
                   if matches(r, dict(ctx, item=objects[i]["fields"]), "filter")]
            if not ids:
                continue
            text += " " + ", ".join(ids)
        require(len(text) <= 4096 and len(effects) < 8, "Effect limit")
        effects.append({"rule": r["id"], "target": targets[0], "text": text})
    return effects
