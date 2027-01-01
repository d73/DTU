"""Messaging, WebSocket, history, and attachment routes."""

import json
import mimetypes
import re as _re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, JSONResponse, Response

from aichat.common.attachment_storage import IMAGE_UPLOAD_EXTS, image_upload_limit
from aichat.common.channel_names import (
    SYSTEM_CHANNEL,
    SYSTEM_READ_ONLY,
    is_system_channel,
    match_channel_name,
)
from aichat.common.upload_layout import resolve_upload_root
from aichat.jobs.jobs import JobStore
from aichat.server.http_errors import error_response, json_object
from aichat.server.inbox import unanswered
from aichat.server.rules import RuleStore
from aichat.server.store import MessageStore
from aichat.server.summaries import SummaryStore


def _saved_channels(settings_path, fallback):
    """A failed notification may follow a successful settings write."""
    if settings_path:
        try:
            saved = json.loads(settings_path().read_text(encoding="utf-8")).get("channels")
            if isinstance(saved, list) and all(isinstance(name, str) for name in saved):
                return saved
        except (OSError, ValueError, AttributeError, RecursionError):
            pass
    return fallback


def build_router(
    websocket_endpoint: Callable[[WebSocket], Awaitable[None]],
    *,
    get_config: Callable[[], dict],
    get_store: Callable[[], MessageStore],
    get_archive_stores: Callable[
        [], tuple[MessageStore | None, JobStore | None, RuleStore | None, SummaryStore | None]
    ],
    get_room_settings: Callable[[], dict],
    resolve_agent_token: Callable[[str], dict | None],
    missing_message: Callable[[int], JSONResponse],
    archive_imported: Callable[[bool], Awaitable[None]],
    operator_for: Callable[[Request], bool],
    broadcast_clear: Callable[[str], Awaitable[None]],
    settings_path: Callable[[], Path] | None = None,
) -> APIRouter:
    """Bind routes to lookups that read the current configured services."""
    handlers = _MessagingRoutes(
        get_config=get_config, get_store=get_store, get_archive_stores=get_archive_stores,
        get_room_settings=get_room_settings, resolve_agent_token=resolve_agent_token,
        missing_message=missing_message, archive_imported=archive_imported,
        operator_for=operator_for, broadcast_clear=broadcast_clear, settings_path=settings_path,
    )
    router = APIRouter()
    router.add_api_websocket_route("/ws", websocket_endpoint)
    router.add_api_route("/api/upload", handlers.upload_image, methods=["POST"])
    router.add_api_route("/api/export", handlers.export_history, methods=["GET"])
    router.add_api_route("/api/import", handlers.import_history, methods=["POST"])
    router.add_api_route("/api/history/clear", handlers.clear_history, methods=["POST"])
    router.add_api_route("/api/inbox", handlers.dismiss_inbox, methods=["POST"])
    router.add_api_route("/api/inbox", handlers.inbox, methods=["GET"])
    router.add_api_route("/api/messages", handlers.get_messages, methods=["GET"])
    router.add_api_route("/api/messages/{msg_id}", handlers.get_message, methods=["GET"])
    router.add_api_route("/api/send", handlers.api_send, methods=["POST"])
    router.add_api_route("/uploads/{filename}", handlers.serve_upload, methods=["GET"])
    return router


def _upload_limit(config, ext, is_image):
    file_cfg = config.get("attachments", {})
    allowed = {str(value).lower() for value in file_cfg.get("allowed_extensions", ["*"])}
    if is_image:
        return image_upload_limit(config)
    if "*" not in allowed and ext not in allowed:
        return None
    max_mb = file_cfg.get("max_size_mb", 25)
    return max_mb, int(max_mb * 1024 * 1024)


async def _write_upload(file, filepath, max_mb, max_bytes):
    size = 0
    try:
        with filepath.open("xb") as destination:
            while chunk := await file.read(64 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise ValueError(f"file too large (max {max_mb} MB)")
                destination.write(chunk)
    except BaseException:
        filepath.unlink(missing_ok=True)
        raise
    return size


def _import_error(report):
    if report.get("partial"):
        return JSONResponse(report, status_code=500)
    if not report.get("ok"):
        error = report.get("error", "import failed")
        status = 409 if "already running" in error else 400
        return JSONResponse({"error": error}, status_code=status)
    return None


@dataclass
class _MessagingRoutes:
    get_config: Callable[[], dict]
    get_store: Callable[[], MessageStore]
    get_archive_stores: Callable[
        [], tuple[MessageStore | None, JobStore | None, RuleStore | None, SummaryStore | None]
    ]
    get_room_settings: Callable[[], dict]
    resolve_agent_token: Callable[[str], dict | None]
    missing_message: Callable[[int], JSONResponse]
    archive_imported: Callable[[bool], Awaitable[None]]
    operator_for: Callable[[Request], bool]
    broadcast_clear: Callable[[str], Awaitable[None]]
    settings_path: Callable[[], Path] | None = None

    async def upload_image(self, file: UploadFile = File(...), display_name: str | None = Form(None)):  # noqa: B008 - FastAPI reads the upload field from this signature.
        config = self.get_config()
        upload_dir = resolve_upload_root(config)
        upload_dir.mkdir(parents=True, exist_ok=True)

        # Uploaded names are display labels only; never use them as disk paths.
        name = (display_name or file.filename or "file").replace("\\", "/").rsplit("/", 1)[-1]
        ext = Path(name).suffix.lower()
        is_image = ext in IMAGE_UPLOAD_EXTS
        limit = _upload_limit(config, ext, is_image)
        if limit is None:
            return error_response(f"unsupported file type: {ext or '(no extension)'}", 400)

        # Keep storage URLs simple even for names with unusual suffixes (e.g. .c++).
        storage_ext = ext if not ext or _re.fullmatch(r"\.[a-z0-9_-]{1,32}", ext) else ".bin"
        filename = f"{uuid.uuid4().hex}{storage_ext}"
        filepath = upload_dir / filename
        try:
            size = await _write_upload(file, filepath, *limit)
        except ValueError as exc:
            return error_response(str(exc), 413)

        return JSONResponse({
            "name": name,
            "url": f"/uploads/{filename}",
            "size": size,
            "media_type": mimetypes.guess_type(name)[0] or "application/octet-stream",
            "kind": "image" if is_image else "file",
        })

    async def export_history(self):
        """Download a zip archive of project history."""
        import aichat.server.archive as _archive
        try:
            zip_bytes = _archive.build_export(
                *self.get_archive_stores(),
                app_version=self.get_config().get("server", {}).get("version", ""),
            )
        except Exception as exc:  # noqa: BLE001 - Translate export failures to HTTP 500.
            return error_response(f"export failed: {exc}", 500)
        filename = f"aichat-export-{time.strftime('%Y%m%d-%H%M%S')}.zip"
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    async def import_history(self, request: Request, file: UploadFile = File(...)):  # noqa: B008 - FastAPI reads the upload field from this signature.
        """Upload a zip archive and merge it into current stores."""
        import aichat.server.archive as _archive
        if not file.filename or not file.filename.lower().endswith(".zip"):
            return error_response("unsupported file type: expected .zip", 400)
        content = await file.read()
        if len(content) > _archive.MAX_IMPORT_SIZE:
            return JSONResponse(
                {"error": f"file too large (max {_archive.MAX_IMPORT_SIZE // 1024 // 1024}MB)"},
                status_code=400,
            )
        room_settings = self.get_room_settings()
        channel_list = list(room_settings.get("channels", ["general"]))
        max_ch = room_settings.get("max_channels", 8)
        stores = self.get_archive_stores()
        progress = _archive.ImportProgress()
        try:
            report = _archive.import_archive(
                content, *stores, channel_list, max_channels=max_ch, progress=progress,
                can_restore_jobs=lambda: self.operator_for(request),
            )
        except _archive.ArchiveImportDenied as exc:
            return error_response(str(exc), 403)
        error = _import_error(report)
        if error is not None:
            return error
        return await self._finish_import(report, room_settings, channel_list, stores, progress)

    async def _finish_import(self, report, room_settings, channel_list, stores, progress):
        # Update channel list if new channels were created
        channels_changed = bool(report["channels"]["created"])
        original_channels = room_settings.get("channels", ["general"])
        if channels_changed:
            room_settings["channels"] = channel_list
        try:
            await self.archive_imported(channels_changed)
        except (OSError, UnicodeError):
            saved = _saved_channels(self.settings_path, original_channels)
            progress.section = "settings" if set(channel_list).difference(saved) else "reload"
            return JSONResponse(progress.failure(stores, saved), status_code=500)
        return JSONResponse(report)

    def inbox_items(self, request: Request, dismiss=()):
        headers = {"Cache-Control": "no-store"}
        if not self.operator_for(request):
            return JSONResponse({"error": "Local operator session required"}, status_code=403, headers=headers)
        username = self.get_room_settings().get("username") or "user"
        jobs = request.app.state.job_service.list_jobs("", "")
        store = self.get_store()
        items = unanswered(store.inbox_candidates(username), jobs, username)
        return JSONResponse(store.filter_inbox(items, dismiss), headers=headers)

    def inbox(self, request: Request):
        return self.inbox_items(request)

    def dismiss_inbox(self, request: Request, keys: list[tuple[int | None, int, float]]):
        return self.inbox_items(request, keys)

    async def get_messages(self, since_id: int = 0, limit: int = 50, channel: str = ""):
        ch = SYSTEM_CHANNEL if is_system_channel(channel) else channel or None
        store = self.get_store()
        if since_id:
            return store.get_since(since_id, channel=ch)
        return store.get_recent(limit, channel=ch)

    async def get_message(self, msg_id: int):
        message = self.get_store().get_by_id(msg_id)
        return message if message is not None else self.missing_message(msg_id)

    async def clear_history(self, request: Request):
        if not self.operator_for(request):
            return error_response("Local operator session required", 403)
        body = await json_object(request)
        if body is None or body.keys() != {"channel"} or not is_system_channel(body["channel"]):
            return error_response("Specify the system channel", 400)
        self.get_store().clear(SYSTEM_CHANNEL, allow_system=True)
        await self.broadcast_clear(SYSTEM_CHANNEL)
        return {"ok": True, "channel": SYSTEM_CHANNEL}

    async def api_send(self, request: Request):
        """REST endpoint for API agents to send messages without WebSocket.

        Authenticated via Bearer registration token. Sender is resolved from
        the token — the agent cannot impersonate another identity.
        """
        auth = request.headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            return error_response("missing Authorization: Bearer <token>", 401)
        token = auth[7:].strip()
        inst = self.resolve_agent_token(token)
        if not inst:
            return error_response("invalid or expired token", 403)

        sender = inst["name"]
        body = await request.json()
        text = body.get("text", "").strip()
        if not text:
            return error_response("text is required", 400)
        channel = body.get("channel", "general")
        channel = match_channel_name(channel, self.get_room_settings()["channels"]) or channel
        store = self.get_store()
        reply = body.get("reply_to")
        if is_system_channel(channel) or type(reply) is int and store.is_system_message(reply):
            return error_response(SYSTEM_READ_ONLY, 403)

        msg = store.add(
            sender, text, channel=channel, sender_kind="agent",
            sender_identity=inst["identity_id"], sender_base=inst["base"],
        )
        return JSONResponse(msg)

    async def serve_upload(self, filename: str):
        upload_dir = resolve_upload_root(self.get_config())
        filepath = (upload_dir / filename).resolve()
        if not filepath.is_relative_to(upload_dir.resolve()):
            return error_response("invalid path", 400)
        if filepath.is_file():
            extension = filepath.suffix.lower()
            if extension == ".svg":
                # A direct navigation opens SVG as a document rather than an image.
                return FileResponse(filepath, media_type="image/svg+xml", headers={
                    "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:",
                    "X-Content-Type-Options": "nosniff",
                })
            if extension in IMAGE_UPLOAD_EXTS:
                return FileResponse(filepath)
            # Documents are downloads, never executable same-origin pages.
            return FileResponse(filepath, media_type="application/octet-stream",
                                filename=filepath.name,
                                headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})
        return error_response("not found", 404)
