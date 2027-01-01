"""Rule HTTP handlers and the shared reminder event."""

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from aichat.common.channel_names import SYSTEM_READ_ONLY, is_system_channel
from aichat.server.http_errors import error_response, json_object
from aichat.server.rules import RuleStore
from aichat.server.rules_text import RuleTextError, StaleRulePreview

log = logging.getLogger(__name__)


def _operator_required() -> JSONResponse:
    return error_response("Local operator session required", 403)


def _text_errors(errors: list[dict]) -> JSONResponse:
    return JSONResponse({"errors": errors}, status_code=422)


async def _import_body(request: Request) -> dict:
    body = await json_object(request)
    if body is None or not isinstance(body.get("text"), str):
        raise RuleTextError([{"line": 1, "message": "Provide rule text as a JSON string."}])
    return body


async def remind_rules(rules: RuleStore, broadcast: Callable[[str], Awaitable[None]]) -> None:
    rules.set_remind()
    await broadcast(json.dumps({"type": "rules_remind", "data": {}}))


def add_routes(
    router: APIRouter,
    *,
    missing_message: Callable[[int], JSONResponse],
    broadcast: Callable[[str], Awaitable[None]],
    refresh_interval: Callable[[], int],
    operator_for: Callable[[Request], str | None],
) -> None:
    handlers = _RuleRoutes(missing_message, broadcast, refresh_interval, operator_for)
    router.add_api_route("/api/messages/{msg_id}/resolve_rule_proposal", handlers.resolve_rule_proposal, methods=["POST"])
    router.add_api_route("/api/messages/{msg_id}/demote_rule_proposal", handlers.demote_rule_proposal, methods=["POST"])
    router.add_api_route("/api/rules", handlers.get_rules, methods=["GET"])
    router.add_api_route("/api/rules/active", handlers.get_active_rules, methods=["GET"])
    router.add_api_route("/api/rules/export", handlers.export_rules, methods=["GET"])
    router.add_api_route("/api/rules/import/preview", handlers.preview_import, methods=["POST"])
    router.add_api_route("/api/rules/import/apply", handlers.apply_import, methods=["POST"])
    router.add_api_route("/api/rules/remind", handlers.remind_agents, methods=["POST"])
    router.add_api_route("/api/rules/agent_sync/{agent_name}", handlers.report_rule_sync, methods=["POST"])
    router.add_api_route("/api/rules/freshness", handlers.get_rules_freshness, methods=["GET"])


def _import_epoch(body):
    epoch = body.get("epoch")
    if type(epoch) is not int or epoch < 0:
        raise RuleTextError([{"line": 1, "message": "Provide the epoch from the import preview."}])
    return epoch


def _apply_proposal_action(rules, meta, action):
    rule_id = meta.get("rule_id")
    if rule_id is None or action not in ("activate", "draft", "dismiss"):
        return error_response("invalid action", 400)
    if action == "dismiss":
        rules.delete(int(rule_id))
        meta["status"] = "dismissed"
        return None
    change = rules.activate if action == "activate" else rules.make_draft
    if not change(int(rule_id)):
        return error_response("Rule no longer exists.", 409)
    meta["status"] = "activated" if action == "activate" else "drafted"
    return None


@dataclass
class _RuleRoutes:
    missing_message: Callable[[int], JSONResponse]
    broadcast: Callable[[str], Awaitable[None]]
    refresh_interval: Callable[[], int]
    operator_for: Callable[[Request], str | None]

    def proposal(self, store, msg_id):
        msg = store.get_by_id(msg_id)
        if not msg:
            return self.missing_message(msg_id)
        if is_system_channel(msg.get("channel")):
            return error_response(SYSTEM_READ_ONLY, 403)
        if msg.get("type") != "rule_proposal":
            return error_response("not a rule proposal", 400)
        return msg

    async def update_proposal(self, store, msg_id, changes):
        updated = store.update_message(msg_id, changes)
        if updated:
            await self.broadcast(json.dumps({"type": "edit", "message": updated}))
        return updated or {"ok": True}

    async def resolve_rule_proposal(self, msg_id: int, request: Request):
        """Activate or dismiss a rule proposal."""
        store = request.app.state.rule_message_store
        rules = request.app.state.rule_store
        msg = self.proposal(store, msg_id)
        if isinstance(msg, JSONResponse):
            return msg
        body = await request.json()
        action = body.get("action", "")
        meta = dict(msg.get("metadata") or {})
        error = _apply_proposal_action(rules, meta, action)
        if error is not None:
            return error
        return await self.update_proposal(store, msg_id, {"metadata": meta})

    async def demote_rule_proposal(self, msg_id: int, request: Request):
        """Demote a rule_proposal message back to a regular chat message and delete the rule."""
        store = request.app.state.rule_message_store
        rules = request.app.state.rule_store
        msg = self.proposal(store, msg_id)
        if isinstance(msg, JSONResponse):
            return msg
        meta = msg.get("metadata", {})
        rule_id = meta.get("rule_id")
        if rule_id is not None:
            rules.delete(int(rule_id))
        text = meta.get("text", msg.get("text", ""))
        return await self.update_proposal(store, msg_id, {"type": "chat", "text": text, "metadata": {}})

    async def get_rules(self, request: Request):
        """Get all rules (all states)."""
        return JSONResponse(request.app.state.rule_store.list_all())

    async def get_active_rules(self, request: Request):
        """Get compact active rules for agent injection."""
        from aichat.server.mcp_bridge import roles

        resolve_agent = getattr(request.app.state, "resolve_rule_agent", None)
        agent = resolve_agent(request) if resolve_agent else None
        role = roles.get(agent["name"]) if agent else ""
        if not agent and self.operator_for(request):
            role = None
        data = request.app.state.rule_store.active_list(role, name=agent["name"] if agent else "")
        data["refresh_interval"] = self.refresh_interval()
        return JSONResponse(data)

    async def export_rules(self, request: Request):
        # Like active rules, exports are authenticated by SecurityMiddleware for browsers and agents.
        try:
            text = request.app.state.rule_store.export_text()
        except RuleTextError as exc:
            return _text_errors(exc.errors)
        return PlainTextResponse(
            text, headers={"Content-Disposition": 'attachment; filename="aichat-rules.txt"'},
        )

    async def preview_import(self, request: Request):
        if not self.operator_for(request):
            return _operator_required()
        try:
            body = await _import_body(request)
            return request.app.state.rule_store.preview_text(body["text"])
        except RuleTextError as exc:
            return _text_errors(exc.errors)

    async def apply_import(self, request: Request):
        operator = self.operator_for(request)
        if not operator:
            return _operator_required()
        try:
            body = await _import_body(request)
            epoch = _import_epoch(body)
            return request.app.state.rule_store.apply_text(body["text"], epoch, operator)
        except StaleRulePreview as exc:
            return error_response(str(exc), 409)
        except RuleTextError as exc:
            return _text_errors(exc.errors)
        except OSError:
            log.exception("Could not save the rules text import")
            return error_response("Could not save the rules import.", 500)

    async def remind_agents(self, request: Request):
        """Set remind flag — agents get rules on next trigger."""
        await remind_rules(request.app.state.rule_store, self.broadcast)
        return JSONResponse({"ok": True})

    async def report_rule_sync(self, agent_name: str, request: Request):
        """Wrapper reports that an agent has seen rules at a given epoch."""
        body = await json_object(request)
        if body is None:
            return error_response("invalid json", 400)
        epoch = body.get("epoch", 0)
        rules = request.app.state.rule_store
        rules.report_agent_sync(agent_name, epoch)
        # Clear remind flag once any agent has seen the updated rules
        rules.clear_remind()
        return JSONResponse({"ok": True})

    async def get_rules_freshness(self, request: Request):
        """Get per-agent sync status."""
        return JSONResponse(request.app.state.rule_store.agent_freshness())
