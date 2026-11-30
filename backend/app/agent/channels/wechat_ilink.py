"""WeChat iLink (ClawBot) official protocol channel adapter for the YZPT Personal Bot.

Reference & protocol semantics aligned with `gfydfhcf/wechat-ilink-muse-bridge`:
- Official Tencent iLink HTTPS JSON endpoints (`https://ilinkai.weixin.qq.com`, `channel_version=2.4.10`).
- QR Code login (`get_bot_qrcode` -> `get_qrcode_status`) with inline SVG QR generation.
- Deny-by-default Owner allowlist (`owner.json`) + time-boxed 10-minute first-message owner binding
  window + `unknown_senders.json` desktop-only approval queue.
- 35s HTTP long-polling (`getupdates`) with two-phase commit (`seen_ids` persisted BEFORE cursor),
  inbound `message_id` deduplication, `-14` token-stale 1-hour backoff before declaring expiry.
- Rapid multi-message burst coalescing + typing status indicator (`getconfig` / `sendtyping`).
- Proactive push (`proactive`) via cached `context_token` with same-`client_id` tokenless fallback,
  durable send idempotency ledger (`send_ledger.json`), empty / `--flag` text guard, and local
  quote resolution cache (`quote_cache.json`).
- Encrypted C2C CDN media download & upload (`novac2c.cdn.weixin.qq.com/c2c`, AES-128-ECB + PKCS7).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from http.client import IncompleteRead
from pathlib import Path
from typing import Any, Literal

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from ...core import UserError, uid
from .base import (
    ChannelAdapter,
    ChannelHealthView,
    InboundChannelBatch,
    InboundChannelItem,
    InboundHandler,
)

DEFAULT_BASE_URL = "https://ilinkai.weixin.qq.com"
CDN_BASE_URL = "https://novac2c.cdn.weixin.qq.com/c2c"
CHANNEL_VERSION = "2.4.10"

# MessageItemType: TEXT=1, IMAGE=2, VOICE=3, FILE=4, VIDEO=5
ITEM_TYPE_NAMES: dict[int, Literal["text", "image", "voice", "file", "video"]] = {
    1: "text",
    2: "image",
    3: "voice",
    4: "file",
    5: "video",
}
ITEM_KEY = {2: "image_item", 3: "voice_item", 4: "file_item", 5: "video_item"}
# getuploadurl media_type enum differs from MessageItemType: 1=IMG, 2=VID, 3=FILE, 4=VOICE
UPLOAD_MEDIA_TYPE = {2: 1, 3: 4, 4: 3, 5: 2}

SEEN_CAP = 500
SEND_AUDIT_CAP = 1000
SEND_LEDGER_TTL = 86400
QUOTE_CACHE_TTL = 30 * 86400
QUOTE_CACHE_CAP = 5000
MEDIA_MAX_BYTES = 100 * 1024 * 1024
TOKEN_STALE_WINDOW = 3600
BIND_DEFAULT_SECONDS = 600
TYPING_TICKET_TTL = 540
BURST_IDLE_SECONDS = 3.0

WELCOME_BIND_TEXT = (
    "已成功绑定育种表型个人助理！\n"
    "当前微信账号已设为唯一 Owner（陌生人消息将被自动拦截）。"
    "现在你可以直接在微信中向我提问、查询各育种项目进展、设置提醒或委派分析任务。"
)


class LedgerCorruptError(RuntimeError):
    """Raised when send_ledger.json is unreadable; keyed sends fail closed to prevent duplicates."""


class UnknownSenderView(BaseModel):
    sender_id: str
    first_seen: int
    last_seen: int
    count: int


class WeChatQrStartView(BaseModel):
    qrcode: str
    qrcode_image_data_url: str
    expires_in_seconds: int = 240


class WeChatQrStatusView(BaseModel):
    qrcode: str
    status: Literal["wait", "scaned", "confirmed", "expired", "canceled", "verify", "error"]
    authenticated: bool = False
    bind_window_open: bool = False
    bind_expires_at: float | None = None
    detail: str | None = None


class WeChatILinkConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = None
    burst_idle_seconds: float | None = Field(default=None, ge=0.5, le=30.0)


class WeChatILinkStatus(BaseModel):
    enabled: bool
    authenticated: bool
    token_expired: bool = False
    token_stale: bool = False
    login_at: int | None = None
    ilink_bot_id: str | None = None
    owner_id: str | None = None
    owner_ids: list[str] = Field(default_factory=list)
    context_token_ready: bool = False
    bind_window_open: bool = False
    bind_expires_at: float | None = None
    polling_active: bool = False
    pending_count: int = 0
    unknown_senders: list[UnknownSenderView] = Field(default_factory=list)
    last_poll_at: int | None = None
    last_error: str | None = None
    burst_idle_seconds: float = BURST_IDLE_SECONDS


def render_qr_svg_data_url(content: str) -> str:
    """Render QR content into a crisp self-contained `data:image/svg+xml;base64,...` URI."""
    from reportlab.graphics import renderSVG
    from reportlab.graphics.barcode import qr
    from reportlab.graphics.shapes import Drawing, Rect

    widget = qr.QrCodeWidget(content)
    bounds = widget.getBounds()
    width = max(bounds[2] - bounds[0], 1.0)
    height = max(bounds[3] - bounds[1], 1.0)
    size = 240.0
    drawing = Drawing(size, size, transform=[size / width, 0, 0, size / height, 0, 0])
    drawing.add(Rect(0, 0, width, height, fillColor=None, strokeColor=None))
    drawing.add(widget)
    svg_bytes = renderSVG.drawToString(drawing).encode("utf-8")
    return "data:image/svg+xml;base64," + base64.b64encode(svg_bytes).decode("ascii")


def aes_ecb_encrypt(plaintext: bytes, key: bytes) -> bytes:
    padder = PKCS7(128).padder()
    padded = padder.update(plaintext) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return encryptor.update(padded) + encryptor.finalize()


def aes_ecb_decrypt(ciphertext: bytes, key: bytes) -> bytes:
    decryptor = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    padded = decryptor.update(ciphertext) + decryptor.finalize()
    unpadder = PKCS7(128).unpadder()
    return unpadder.update(padded) + unpadder.finalize()


def parse_aes_key(aes_key_b64: str) -> bytes:
    raw = base64.b64decode(aes_key_b64)
    if len(raw) == 16:
        return raw
    if len(raw) == 32:
        try:
            return bytes.fromhex(raw.decode("ascii"))
        except ValueError:
            pass
    raise ValueError(f"Invalid iLink AES key length: {len(raw)}")


def validate_send_text(text: str | None) -> str | None:
    """Guard against empty text or CLI flag-like accidental payloads (`--key` incident guard)."""
    if text is None or text.strip() == "":
        return "SEND_TEXT_EMPTY"
    if text.strip().startswith("--"):
        return "SEND_TEXT_LOOKS_LIKE_FLAG"
    return None


_TASK_ITEM_RE = re.compile(r"^(\s*)[-*]\s+\[([ xX])\]\s+", re.MULTILINE)
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]+\)")


def format_wechat_markdown(text: str) -> str:
    """Adapt Markdown for WeChat's native renderer (avoid literal `[ ]` task boxes & broken images)."""
    adapted = _TASK_ITEM_RE.sub(
        lambda m: f"{m.group(1)}- {'☑' if m.group(2).lower() == 'x' else '☐'} ",
        text,
    )
    adapted = _MD_IMAGE_RE.sub(lambda m: f"[图片：{m.group(1) or '见附件'}]", adapted)
    if adapted.strip().startswith("--"):
        adapted = "— " + adapted.lstrip("-")
    return adapted.strip()


def media_kind_for_path(path: Path) -> int:
    suffix = path.suffix.lower()
    if suffix in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}:
        return 2  # IMAGE
    if suffix in {".mp4", ".mov"}:
        return 5  # VIDEO
    return 4  # FILE


def _ilink_headers(token: str | None = None, *, qr_status: bool = False) -> dict[str, str]:
    uin = str(random.randint(0, 0xFFFFFFFF))
    hdrs = {
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0",
        "AuthorizationType": "ilink_bot_token",
        "X-WECHAT-UIN": base64.b64encode(uin.encode("ascii")).decode("ascii"),
    }
    if qr_status:
        hdrs["iLink-App-ClientVersion"] = "1"
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    return hdrs


_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_ENV_OPENER = urllib.request.build_opener()


def _is_wechat_domestic_host(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return host.endswith((".weixin.qq.com", ".qq.com", ".wechat.com")) or host in {
        "weixin.qq.com",
        "qq.com",
        "wechat.com",
    }


def _open_wechat_url(req: urllib.request.Request, *, timeout: float):
    """Connect directly to domestic WeChat iLink / C2C CDN endpoints first so overseas
    HTTP_PROXY/HTTPS_PROXY or stale local proxy ports do not stall or reset uploads;
    automatically fall back to system/environment proxy if direct connection fails.
    """
    if _is_wechat_domestic_host(req.full_url):
        try:
            return _DIRECT_OPENER.open(req, timeout=timeout)
        except urllib.error.HTTPError:
            raise
        except Exception as direct_error:
            if urllib.request.getproxies():
                return _ENV_OPENER.open(req, timeout=timeout)
            raise direct_error
    return _ENV_OPENER.open(req, timeout=timeout)


class WeChatILinkChannel(ChannelAdapter):
    """Stateful, self-healing WeChat iLink channel adapter."""

    channel_id = "wechat_ilink"
    display_name = "微信 (iLink)"

    def __init__(
        self,
        settings_directory: Path,
        *,
        on_alert: Callable[[str, str], None] | None = None,
        on_state_change: Callable[[], None] | None = None,
        http_transport: Callable[..., dict[str, Any]] | None = None,
    ):
        self.root = settings_directory / "bot" / "channels" / "wechat_ilink"
        self.media_dir = self.root / "media"
        self.root.mkdir(parents=True, exist_ok=True)
        self.media_dir.mkdir(parents=True, exist_ok=True)

        self.config_file = self.root / "config.json"
        self.session_file = self.root / "session.json"
        self.owner_file = self.root / "owner.json"
        self.contacts_file = self.root / "contacts.json"
        self.seen_file = self.root / "seen_ids.json"
        self.unknown_file = self.root / "unknown_senders.json"
        self.quote_file = self.root / "quote_cache.json"
        self.ledger_file = self.root / "send_ledger.json"
        self.audit_file = self.root / "send_audit.jsonl"
        self.pending_file = self.root / "pending_queue.json"
        self.stale_file = self.root / "token_stale.json"

        self._lock = threading.RLock()
        self._ledger_lock = threading.RLock()
        self._inbound_handler: InboundHandler | None = None
        self._on_alert = on_alert
        self._on_state_change = on_state_change
        self._http_transport = http_transport

        self._running = False
        self._poll_task: asyncio.Task | None = None
        self._flush_task: asyncio.Task | None = None
        self._bind_expires_at: float | None = None
        self._last_poll_at: int | None = None
        self._last_error: str | None = None
        self._token_expired_notified = False
        self._burst_buffer: list[InboundChannelItem] = []
        self._burst_event = asyncio.Event()

    # --- Atomic persistence helpers -------------------------------------------

    def _atomic_write_json(self, path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}-{threading.get_ident()}-{uid()[:6]}")
        try:
            with open(tmp, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False)
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)

    @staticmethod
    def _read_json_dict(path: Path) -> dict[str, Any]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _json_readable_or_absent(path: Path) -> bool:
        if not path.exists():
            return True
        try:
            json.loads(path.read_text(encoding="utf-8"))
            return True
        except (OSError, ValueError):
            return False

    def _read_config(self) -> dict[str, Any]:
        with self._lock:
            raw = self._read_json_dict(self.config_file)
            return {
                "enabled": bool(raw.get("enabled", True)),
                "burst_idle_seconds": float(raw.get("burst_idle_seconds", BURST_IDLE_SECONDS)),
            }

    def update_config(self, body: WeChatILinkConfigUpdate) -> WeChatILinkStatus:
        with self._lock:
            cfg = self._read_config()
            if body.enabled is not None:
                cfg["enabled"] = body.enabled
            if body.burst_idle_seconds is not None:
                cfg["burst_idle_seconds"] = body.burst_idle_seconds
            self._atomic_write_json(self.config_file, cfg)
        self._ensure_poll_loop()
        if self._on_state_change:
            self._on_state_change()
        return self.status()

    def _load_session(self) -> dict[str, Any]:
        with self._lock:
            return self._read_json_dict(self.session_file)

    def _save_session(self, session_data: dict[str, Any]) -> None:
        with self._lock:
            self._atomic_write_json(self.session_file, session_data)

    def _load_owners(self) -> tuple[str | None, set[str]]:
        with self._lock:
            data = self._read_json_dict(self.owner_file)
            ids = {str(item) for item in (data.get("owner_ids") or []) if item}
            primary = str(data["owner_id"]) if data.get("owner_id") else None
            if primary:
                ids.add(primary)
            elif ids:
                primary = sorted(ids)[0]
            return primary, ids

    def _save_owners(self, primary: str | None, owner_ids: set[str]) -> None:
        with self._lock:
            ordered = sorted(owner_ids)
            if primary and primary not in owner_ids:
                primary = ordered[0] if ordered else None
            self._atomic_write_json(
                self.owner_file,
                {"owner_id": primary, "owner_ids": ordered},
            )

    def _load_contacts(self) -> dict[str, Any]:
        with self._lock:
            return self._read_json_dict(self.contacts_file)

    def _save_contacts(self, contacts: dict[str, Any]) -> None:
        with self._lock:
            if self._json_readable_or_absent(self.contacts_file):
                self._atomic_write_json(self.contacts_file, contacts)

    def latest_context_token(self, user_id: str | None = None) -> str | None:
        primary, _ = self._load_owners()
        target = user_id or primary
        if not target:
            return None
        entry = self._load_contacts().get(target)
        return entry.get("context_token") if isinstance(entry, dict) else None

    # --- HTTP client ----------------------------------------------------------

    def _base_url(self) -> str:
        session = self._load_session()
        custom = str(session.get("baseurl") or "").strip().rstrip("/")
        if custom.startswith(("https://", "http://")):
            return custom
        return DEFAULT_BASE_URL

    def _api_call(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        token: str | None = None,
        timeout: float = 40.0,
        qr_status: bool = False,
    ) -> dict[str, Any]:
        if self._http_transport is not None:
            return self._http_transport(method, path, body, token=token, timeout=timeout)
        url = path if path.startswith(("https://", "http://")) else f"{self._base_url()}/{path.lstrip('/')}"
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            url,
            data=payload,
            headers=_ilink_headers(token, qr_status=qr_status),
            method=method,
        )
        with _open_wechat_url(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else {}

    # --- QR Login & Owner Binding ---------------------------------------------

    async def start_qr_login(self) -> WeChatQrStartView:
        data = await asyncio.to_thread(
            self._api_call, "GET", "ilink/bot/get_bot_qrcode?bot_type=3", None, timeout=20.0,
        )
        qrcode = str(data.get("qrcode") or "").strip()
        img_content = str(data.get("qrcode_img_content") or "").strip()
        if not qrcode or not img_content:
            raise UserError("获取微信 iLink 登录二维码失败", "wechat_qr_failed", 502)
        if img_content.startswith("data:image/"):
            data_url = img_content
        else:
            data_url = await asyncio.to_thread(render_qr_svg_data_url, img_content)
        return WeChatQrStartView(qrcode=qrcode, qrcode_image_data_url=data_url)

    async def check_qr_status(self, qrcode: str) -> WeChatQrStatusView:
        if not qrcode.strip():
            raise UserError("二维码标识无效", "wechat_qr_invalid", 422)
        encoded = urllib.parse.quote(qrcode.strip(), safe="")
        try:
            st = await asyncio.to_thread(
                self._api_call,
                "GET",
                f"ilink/bot/get_qrcode_status?qrcode={encoded}",
                None,
                timeout=35.0,
                qr_status=True,
            )
        except Exception as error:
            return WeChatQrStatusView(qrcode=qrcode, status="error", detail=type(error).__name__)

        raw_status = str(st.get("status") or "wait")
        redirect = st.get("redirect") or st.get("redirect_url")
        if redirect and raw_status != "confirmed":
            try:
                followed = await asyncio.to_thread(
                    self._api_call, "GET", str(redirect), None, timeout=25.0, qr_status=True,
                )
                if isinstance(followed, dict) and followed.get("bot_token"):
                    st = followed
                    raw_status = str(followed.get("status") or "confirmed")
            except Exception:
                pass

        # Support both flat response (`st["bot_token"]`) and nested (`st["data"]["credentials"]`).
        creds = st
        if not creds.get("bot_token") and isinstance(st.get("data"), dict):
            nested = st["data"].get("credentials") or st["data"]
            if isinstance(nested, dict):
                creds = nested

        if raw_status in ("confirmed", "binded") or st.get("binded_redirect"):
            bot_token = str(creds.get("bot_token") or "").strip()
            if not bot_token:
                return WeChatQrStatusView(qrcode=qrcode, status="error", detail="登录确认但未返回凭据")
            session = self._load_session()
            session.update({
                "bot_token": bot_token,
                "baseurl": str(creds.get("baseurl") or st.get("baseurl") or ""),
                "ilink_bot_id": str(creds.get("ilink_bot_id") or st.get("ilink_bot_id") or ""),
                "ilink_user_id": str(creds.get("ilink_user_id") or st.get("ilink_user_id") or ""),
                "login_at": int(time.time()),
                "token_expired": False,
            })
            self._save_session(session)
            self._clear_token_stale()
            self._token_expired_notified = False
            _, owners = self._load_owners()
            if not owners:
                self.open_bind_window(BIND_DEFAULT_SECONDS)
            else:
                self._ensure_poll_loop()
            if self._on_state_change:
                self._on_state_change()
            return WeChatQrStatusView(
                qrcode=qrcode,
                status="confirmed",
                authenticated=True,
                bind_window_open=self.is_bind_window_open(),
                bind_expires_at=self._bind_expires_at,
            )

        if raw_status in ("need_verify", "verify", "verify_code") or st.get("verify_url"):
            return WeChatQrStatusView(
                qrcode=qrcode, status="verify", detail=str(st.get("verify_url") or "请在手机微信完成验证"),
            )
        if raw_status == "scaned":
            return WeChatQrStatusView(qrcode=qrcode, status="scaned")
        if raw_status == "expired":
            return WeChatQrStatusView(qrcode=qrcode, status="expired")
        if raw_status == "canceled":
            return WeChatQrStatusView(qrcode=qrcode, status="canceled")
        return WeChatQrStatusView(qrcode=qrcode, status="wait")

    def is_bind_window_open(self) -> bool:
        return self._bind_expires_at is not None and time.time() < self._bind_expires_at

    def open_bind_window(self, seconds: int = BIND_DEFAULT_SECONDS) -> WeChatILinkStatus:
        session = self._load_session()
        if not session.get("bot_token"):
            raise UserError("请先扫码登录微信 iLink", "wechat_not_logged_in", 409)
        self._bind_expires_at = time.time() + max(60, min(seconds, 1800))
        self._ensure_poll_loop()
        if self._on_state_change:
            self._on_state_change()
        return self.status()

    def logout(self) -> WeChatILinkStatus:
        with self._lock:
            self.session_file.unlink(missing_ok=True)
            self.stale_file.unlink(missing_ok=True)
            self._bind_expires_at = None
            self._token_expired_notified = False
            self._last_error = None
        if self._on_state_change:
            self._on_state_change()
        return self.status()

    def approve_unknown_sender(self, sender_id: str) -> WeChatILinkStatus:
        sender_id = sender_id.strip()
        if not sender_id:
            raise UserError("发信人 ID 无效", "invalid_sender_id", 422)
        with self._lock:
            primary, owners = self._load_owners()
            owners.add(sender_id)
            self._save_owners(primary or sender_id, owners)
            unknown = self._read_json_dict(self.unknown_file)
            if sender_id in unknown:
                unknown.pop(sender_id, None)
                self._atomic_write_json(self.unknown_file, unknown)
        self._ensure_poll_loop()
        if self._on_state_change:
            self._on_state_change()
        return self.status()

    def remove_owner(self, sender_id: str) -> WeChatILinkStatus:
        sender_id = sender_id.strip()
        with self._lock:
            primary, owners = self._load_owners()
            owners.discard(sender_id)
            next_primary = primary if primary and primary in owners else (sorted(owners)[0] if owners else None)
            self._save_owners(next_primary, owners)
        if self._on_state_change:
            self._on_state_change()
        return self.status()

    # --- Dedupe, Unknown Senders, Quote Cache & Token Stale -------------------

    def _load_seen(self) -> list[str]:
        try:
            data = json.loads(self.seen_file.read_text(encoding="utf-8"))
            return [str(x) for x in data] if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _filter_seen(self, raw_msgs: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
        seen_set = set(self._load_seen())
        kept: list[dict[str, Any]] = []
        new_ids: list[str] = []
        for msg in raw_msgs:
            mid = msg.get("message_id")
            if mid is not None:
                mid_s = str(mid)
                if mid_s in seen_set:
                    continue
                seen_set.add(mid_s)
                new_ids.append(mid_s)
            kept.append(msg)
        return kept, new_ids

    def _commit_poll(self, cursor: str | None, ids: list[str]) -> None:
        """Two-phase commit: persist `seen_ids` BEFORE advancing `cursor`."""
        with self._lock:
            if ids and self._json_readable_or_absent(self.seen_file):
                seen = self._load_seen()
                have = set(seen)
                merged = seen + [i for i in ids if i not in have]
                keep = max(SEEN_CAP, len(ids))
                self._atomic_write_json(self.seen_file, merged[-keep:])
            if cursor and self._json_readable_or_absent(self.session_file):
                session = self._load_session()
                if session.get("bot_token"):
                    session["cursor"] = cursor
                    self._save_session(session)

    def _note_unknown_sender(self, sender_id: str) -> None:
        with self._lock:
            if not self._json_readable_or_absent(self.unknown_file):
                return
            book = self._read_json_dict(self.unknown_file)
            ts = int(time.time())
            entry = book.get(sender_id)
            if not isinstance(entry, dict):
                entry = {"first_seen": ts, "count": 0}
            entry["last_seen"] = ts
            entry["count"] = int(entry.get("count", 0)) + 1
            book[sender_id] = entry
            if len(book) > 100:
                book = dict(sorted(book.items(), key=lambda kv: kv[1].get("last_seen", 0))[-100:])
            self._atomic_write_json(self.unknown_file, book)

    def _list_unknown_senders(self) -> list[UnknownSenderView]:
        book = self._read_json_dict(self.unknown_file)
        items = [
            UnknownSenderView(
                sender_id=k,
                first_seen=int(v.get("first_seen", 0)),
                last_seen=int(v.get("last_seen", 0)),
                count=int(v.get("count", 0)),
            )
            for k, v in book.items()
            if isinstance(v, dict)
        ]
        return sorted(items, key=lambda x: x.last_seen, reverse=True)

    def _load_quote_cache(self) -> dict[str, dict[str, Any]]:
        data = self._read_json_dict(self.quote_file)
        by_id = data.get("by_id") if isinstance(data.get("by_id"), dict) else {}
        by_svr = data.get("by_svr") if isinstance(data.get("by_svr"), dict) else {}
        return {"by_id": by_id, "by_svr": by_svr}

    def _upsert_quote_cache(
        self, entries: dict[str, dict[str, Any]], svr_map: dict[str, str] | None = None,
    ) -> None:
        if not entries and not svr_map:
            return
        try:
            with self._lock:
                cache = self._load_quote_cache()
                cache["by_id"].update(entries)
                if svr_map:
                    cache["by_svr"].update(svr_map)
                ts = int(time.time())
                by_id = {
                    k: v for k, v in cache["by_id"].items()
                    if isinstance(v, dict) and ts - int(v.get("at", 0)) <= QUOTE_CACHE_TTL
                }
                if len(by_id) > QUOTE_CACHE_CAP:
                    ordered = sorted(by_id.items(), key=lambda kv: kv[1].get("at", 0))
                    by_id = dict(ordered[-QUOTE_CACHE_CAP:])
                by_svr = {s: m for s, m in cache["by_svr"].items() if m in by_id}
                self._atomic_write_json(self.quote_file, {"by_id": by_id, "by_svr": by_svr})
        except Exception:
            pass

    def _resolve_quote(
        self,
        cache: dict[str, dict[str, Any]],
        pending_entries: dict[str, dict[str, Any]],
        pending_svr: dict[str, str],
        ref_msg: dict[str, Any],
    ) -> dict[str, Any] | None:
        ref_item = ref_msg.get("message_item") or {}
        target = ref_item.get("msg_id") or ref_msg.get("msg_id")
        if not target and ref_msg.get("svr_id"):
            svr = str(ref_msg["svr_id"])
            target = pending_svr.get(svr) or cache["by_svr"].get(svr)
        if not target:
            return None
        return pending_entries.get(str(target)) or cache["by_id"].get(str(target))

    def _note_token_stale(self) -> bool:
        """Record a `-14` response. Returns True only when `-14` persists past TOKEN_STALE_WINDOW."""
        ts = int(time.time())
        with self._lock:
            existing = self._read_json_dict(self.stale_file)
            first = int(existing.get("first_seen", ts))
            self._atomic_write_json(self.stale_file, {"first_seen": first, "last_seen": ts})
            if ts - first < TOKEN_STALE_WINDOW:
                return False
            self.stale_file.unlink(missing_ok=True)
            session = self._load_session()
            session["token_expired"] = True
            self._save_session(session)
            if not self._token_expired_notified:
                self._token_expired_notified = True
                if self._on_alert:
                    self._on_alert("微信渠道登录已过期", "微信 iLink 授权已失效，请在个人助理渠道设置中重新扫码。")
            return True

    def _clear_token_stale(self) -> None:
        with self._lock:
            self.stale_file.unlink(missing_ok=True)
            session = self._load_session()
            if session.get("token_expired"):
                session["token_expired"] = False
                self._save_session(session)

    # --- Media CDN Download & Upload ------------------------------------------

    @staticmethod
    def _http_get_range(url: str, start: int = 0, timeout: float = 60.0) -> tuple[int, bytes, int | None, bool]:
        hdrs = {"User-Agent": "Mozilla/5.0"}
        if start > 0:
            hdrs["Range"] = f"bytes={start}-"
        req = urllib.request.Request(url, headers=hdrs)
        with _open_wechat_url(req, timeout=timeout) as resp:
            status = resp.status
            total: int | None = None
            cr = resp.headers.get("Content-Range")
            if cr and "/" in cr:
                try:
                    total = int(cr.rsplit("/", 1)[1])
                except ValueError:
                    pass
            if total is None and (cl := resp.headers.get("Content-Length")):
                try:
                    total = int(cl) + (start if status == 206 else 0)
                except ValueError:
                    pass
            try:
                data = resp.read()
                complete = True
            except IncompleteRead as partial:
                data = partial.partial or b""
                complete = False
            return status, data, total, complete

    def _download_media_sync(self, item: dict[str, Any], item_type: int) -> str | None:
        key_name = ITEM_KEY.get(item_type)
        if not key_name:
            return None
        sub = item.get(key_name) or {}
        media = sub.get("media") or {}
        aes_key_b64 = media.get("aes_key")
        if not aes_key_b64 and (aes_hex := sub.get("aeskey")):
            aes_key_b64 = base64.b64encode(bytes.fromhex(aes_hex)).decode("ascii")
        if not aes_key_b64:
            return None
        aes_key = parse_aes_key(aes_key_b64)
        full_url = media.get("full_url")
        eqp = media.get("encrypt_query_param")
        if full_url:
            url = str(full_url)
        elif eqp:
            url = f"{CDN_BASE_URL}/download?encrypted_query_param={urllib.parse.quote(str(eqp), safe='')}"
        else:
            return None

        ciphertext = b""
        total: int | None = None
        for attempt in range(4):
            try:
                status, chunk, total, complete = self._http_get_range(url, start=len(ciphertext))
            except Exception:
                time.sleep(1.5 * (attempt + 1))
                continue
            if total is not None and total > MEDIA_MAX_BYTES:
                return None
            ciphertext = (ciphertext + chunk) if (status == 206 and ciphertext) else chunk
            if len(ciphertext) > MEDIA_MAX_BYTES:
                return None
            if (total is not None and len(ciphertext) >= total) or (complete and ciphertext):
                break
            time.sleep(1.5 * (attempt + 1))
        if not ciphertext or (total is not None and len(ciphertext) < total):
            return None
        plaintext = aes_ecb_decrypt(ciphertext, aes_key)
        ext = {2: "jpg", 3: "silk", 4: "bin", 5: "mp4"}.get(item_type, "bin")
        if item_type == 4:
            fname = str(sub.get("file_name") or "")
            if "." in fname:
                clean_ext = re.sub(r"[^A-Za-z0-9]", "", fname.rsplit(".", 1)[-1])[:8]
                if clean_ext:
                    ext = clean_ext.lower()
        self.media_dir.mkdir(parents=True, exist_ok=True)
        out_path = self.media_dir / f"{int(time.time())}_{random.randint(0, 0xFFFFFF):06x}.{ext}"
        out_path.write_bytes(plaintext)
        try:
            os.chmod(out_path, 0o600)
        except OSError:
            pass
        return str(out_path)

    def _upload_media_sync(
        self, to_user_id: str, data: bytes, media_type: int, token: str,
    ) -> dict[str, Any]:
        key = os.urandom(16)
        aeskey_hex = key.hex()
        ciphertext = aes_ecb_encrypt(data, key)
        raw_md5 = hashlib.md5(data).hexdigest()
        last_error: Exception | None = None
        for attempt in range(1, 5):
            filekey = f"{random.getrandbits(128):032x}"
            body = {
                "filekey": filekey,
                "media_type": UPLOAD_MEDIA_TYPE[media_type],
                "to_user_id": to_user_id,
                "rawsize": len(data),
                "rawfilemd5": raw_md5,
                "filesize": len(ciphertext),
                "aeskey": aeskey_hex,
                "no_need_thumb": True,
                "base_info": {"channel_version": CHANNEL_VERSION},
            }
            try:
                resp = self._api_call("POST", "ilink/bot/getuploadurl", body, token=token, timeout=25.0)
                upload_param = resp.get("upload_param")
                full_url = resp.get("upload_full_url")
                if not upload_param and not full_url:
                    raise RuntimeError(f"getuploadurl missing upload_param (ret={resp.get('ret')}, code={resp.get('code')})")
                url = str(full_url) if full_url else (
                    f"{CDN_BASE_URL}/upload?encrypted_query_param="
                    f"{urllib.parse.quote(str(upload_param), safe='')}&filekey={filekey}"
                )
                req = urllib.request.Request(
                    url,
                    data=ciphertext,
                    method="POST",
                    headers={
                        "Content-Type": "application/octet-stream",
                        "Content-Length": str(len(ciphertext)),
                        "User-Agent": "Mozilla/5.0",
                    },
                )
                with _open_wechat_url(req, timeout=90.0) as cdn_resp:
                    download_param = cdn_resp.headers.get("x-encrypted-param")
                if not download_param:
                    raise RuntimeError("CDN upload missing x-encrypted-param")
                return {
                    "media": {
                        "encrypt_query_param": download_param,
                        "aes_key": base64.b64encode(aeskey_hex.encode("ascii")).decode("ascii"),
                        "encrypt_type": 1,
                    },
                    "md5": raw_md5,
                    "rawsize": len(data),
                    "cipher_size": len(ciphertext),
                }
            except Exception as error:
                last_error = error
                logger.warning(
                    "WeChat C2C media upload attempt {}/4 failed ({}): {}",
                    attempt,
                    type(error).__name__,
                    error,
                )
                if attempt < 4:
                    time.sleep(1.0 * attempt)
        assert last_error is not None
        raise last_error

    @staticmethod
    def _build_media_item(path: Path, uploaded: dict[str, Any], media_type: int) -> dict[str, Any]:
        if media_type == 2:
            return {"type": 2, "image_item": {"media": uploaded["media"], "mid_size": uploaded["cipher_size"]}}
        if media_type == 5:
            return {"type": 5, "video_item": {"media": uploaded["media"], "video_size": uploaded["cipher_size"]}}
        return {
            "type": 4,
            "file_item": {
                "media": uploaded["media"],
                "file_name": path.name,
                "md5": uploaded["md5"],
                "len": str(uploaded["rawsize"]),
            },
        }

    # --- Send Ledger, Audit & Outbound Delivery -------------------------------

    def _audit_send(
        self, direction: str, to_user_id: str, client_id: str | None, result: str, error: str | None = None,
    ) -> None:
        try:
            row = {"ts": int(time.time()), "direction": direction, "to": to_user_id, "client_id": client_id, "result": result}
            if error:
                row["error"] = error[:120]
            with self._lock:
                with open(self.audit_file, "a", encoding="utf-8") as stream:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                lines = self.audit_file.read_text(encoding="utf-8").splitlines(keepends=True)
                if len(lines) > SEND_AUDIT_CAP:
                    self.audit_file.write_text("".join(lines[-SEND_AUDIT_CAP:]), encoding="utf-8")
        except Exception:
            pass

    def _load_send_ledger(self) -> dict[str, Any]:
        if not self.ledger_file.exists():
            return {}
        try:
            data = json.loads(self.ledger_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise LedgerCorruptError(f"Corrupt send ledger: {error}") from error
        if not isinstance(data, dict):
            raise LedgerCorruptError("Send ledger root must be JSON object")
        return data

    def _resolve_send_intent(self, key: str) -> tuple[str, bool]:
        ts = int(time.time())
        book = self._load_send_ledger()
        ent = book.get(key)
        if isinstance(ent, dict) and ts - int(ent.get("at", 0)) < SEND_LEDGER_TTL:
            if ent.get("status") == "sent" or (ent.get("status") is None and ent.get("result") == "ok"):
                return str(ent.get("client_id") or ""), True
            if ent.get("status") == "intent" and ent.get("client_id"):
                return str(ent["client_id"]), False
        client_id = f"yzpt-ilink-{random.randint(0, 0xFFFFFFFF):08x}"
        pruned = {
            k: v for k, v in book.items()
            if isinstance(v, dict) and ts - int(v.get("at", 0)) < SEND_LEDGER_TTL
        }
        pruned[key] = {"client_id": client_id, "at": ts, "status": "intent"}
        self._atomic_write_json(self.ledger_file, pruned)
        return client_id, False

    def _mark_ledger_sent(self, key: str, client_id: str) -> None:
        ts = int(time.time())
        book = self._load_send_ledger()
        pruned = {
            k: v for k, v in book.items()
            if isinstance(v, dict) and ts - int(v.get("at", 0)) < SEND_LEDGER_TTL
        }
        pruned[key] = {"client_id": client_id, "at": ts, "status": "sent", "result": "ok"}
        self._atomic_write_json(self.ledger_file, pruned)

    @staticmethod
    def _classify_send_response(data: dict[str, Any]) -> Literal["ok", "token_expired", "app_error"]:
        code = data.get("code", 0)
        if code == -14:
            return "token_expired"
        if (
            code != 0
            or data.get("ret", 0) not in (0, None)
            or "prepare failed" in str(data.get("errmsg", ""))
            or not data.get("message_id")
        ):
            return "app_error"
        return "ok"

    @classmethod
    def _needs_tokenless_retry(cls, data: dict[str, Any]) -> bool:
        if cls._classify_send_response(data) != "ok":
            return True
        if data.get("ret") == -2:
            return True
        return "prepare failed" in str(data.get("errmsg", ""))

    def _send_item_sync(
        self,
        to_user_id: str,
        context_token: str | None,
        item: dict[str, Any],
        *,
        proactive: bool,
        idempotency_key: str | None = None,
        quote_text: str = "",
        quote_kind: str = "text",
    ) -> bool:
        session = self._load_session()
        token = str(session.get("bot_token") or "")
        if not token:
            return False

        with self._ledger_lock:
            if idempotency_key:
                client_id, already = self._resolve_send_intent(idempotency_key)
                if already:
                    return True
            else:
                client_id = f"yzpt-ilink-{random.randint(0, 0xFFFFFFFF):08x}"

            ctx = context_token or (self.latest_context_token(to_user_id) if proactive else None)
            if proactive and not ctx:
                # Even without cached context_token, attempt tokenless push once if owner_id is known.
                ctx = None

            def post_msg(use_ctx: str | None) -> dict[str, Any]:
                msg_body: dict[str, Any] = {
                    "from_user_id": "",
                    "to_user_id": to_user_id,
                    "client_id": client_id,
                    "message_type": 2,
                    "message_state": 2,
                    "item_list": [item],
                }
                if use_ctx:
                    msg_body["context_token"] = use_ctx
                return self._api_call(
                    "POST",
                    "ilink/bot/sendmessage",
                    {"msg": msg_body, "base_info": {"channel_version": CHANNEL_VERSION}},
                    token=token,
                    timeout=40.0,
                )

            data: dict[str, Any] = {}
            for attempt in (1, 2):
                try:
                    data = post_msg(ctx)
                    break
                except Exception as error:
                    self._audit_send("proactive" if proactive else "reply", to_user_id, client_id, "exception", type(error).__name__)
                    if attempt == 1 and not proactive:
                        time.sleep(2.0)
                        continue
                    return False

            outcome = self._classify_send_response(data)
            if outcome == "token_expired":
                self._note_token_stale()
                return False

            if proactive and ctx and self._needs_tokenless_retry(data):
                try:
                    data = post_msg(None)
                except Exception as error:
                    self._audit_send("proactive", to_user_id, client_id, "exception_retry", type(error).__name__)
                    return False
                outcome = self._classify_send_response(data)
                if outcome == "token_expired":
                    self._note_token_stale()
                    return False

            if outcome != "ok":
                self._audit_send("proactive" if proactive else "reply", to_user_id, client_id, "app_error")
                return False

            if idempotency_key:
                self._mark_ledger_sent(idempotency_key, client_id)

            self._clear_token_stale()
            self._audit_send("proactive" if proactive else "reply", to_user_id, client_id, "ok")
            if msg_id := data.get("message_id"):
                self._upsert_quote_cache({
                    str(msg_id): {
                        "text": quote_text[:1000],
                        "kind": quote_kind,
                        "from": "bot",
                        "at": int(time.time()),
                    }
                })
            return True

    async def send_reply_text(
        self, to_user_id: str, context_token: str | None, text: str, *, idempotency_key: str | None = None,
    ) -> bool:
        formatted = format_wechat_markdown(text)
        if err := validate_send_text(formatted):
            self._audit_send("reply", to_user_id, None, "refused", err)
            return False
        item = {"type": 1, "text_item": {"text": formatted}}
        return await asyncio.to_thread(
            self._send_item_sync,
            to_user_id,
            context_token,
            item,
            proactive=not bool(context_token),
            idempotency_key=idempotency_key,
            quote_text=formatted,
            quote_kind="text",
        )

    async def send_proactive_text(self, text: str, *, idempotency_key: str | None = None) -> bool:
        primary, _ = self._load_owners()
        if not primary:
            return False
        formatted = format_wechat_markdown(text)
        if err := validate_send_text(formatted):
            self._audit_send("proactive", primary, None, "refused", err)
            return False
        item = {"type": 1, "text_item": {"text": formatted}}
        return await asyncio.to_thread(
            self._send_item_sync,
            primary,
            None,
            item,
            proactive=True,
            idempotency_key=idempotency_key,
            quote_text=formatted,
            quote_kind="text",
        )

    async def send_file(
        self,
        path: Path,
        *,
        to_user_id: str | None = None,
        context_token: str | None = None,
        proactive: bool = True,
        idempotency_key: str | None = None,
    ) -> bool:
        primary, _ = self._load_owners()
        recipient = to_user_id or primary
        session = self._load_session()
        token = str(session.get("bot_token") or "")
        if not recipient or not token or not path.is_file():
            return False
        size = path.stat().st_size
        if size == 0 or size > MEDIA_MAX_BYTES:
            return False
        media_type = media_kind_for_path(path)

        def upload_and_send() -> bool:
            try:
                raw_bytes = path.read_bytes()
                uploaded = self._upload_media_sync(recipient, raw_bytes, media_type, token)
            except Exception as error:
                self._audit_send(
                    "proactive" if proactive else "reply",
                    recipient,
                    None,
                    "upload_error",
                    f"{type(error).__name__}: {error}",
                )
                logger.warning(
                    "WeChat send_file failed for {} ({}): {}",
                    path.name,
                    type(error).__name__,
                    error,
                )
                return False
            item = self._build_media_item(path, uploaded, media_type)
            return self._send_item_sync(
                recipient,
                context_token,
                item,
                proactive=proactive,
                idempotency_key=idempotency_key,
                quote_text=path.name,
                quote_kind=ITEM_TYPE_NAMES.get(media_type, "file"),
            )

        return await asyncio.to_thread(upload_and_send)

    async def send_proactive_file(self, path: Path, *, idempotency_key: str | None = None) -> bool:
        return await self.send_file(path, proactive=True, idempotency_key=idempotency_key)

    # --- Typing Indicator (`getconfig` + `sendtyping`) ------------------------

    def _set_typing_sync(self, to_user_id: str, start: bool) -> None:
        session = self._load_session()
        token = str(session.get("bot_token") or "")
        if not token or not to_user_id:
            return
        try:
            contacts = self._load_contacts()
            entry = contacts.get(to_user_id)
            if not isinstance(entry, dict):
                return
            ts = int(time.time())
            ticket = entry.get("typing_ticket")
            if not ticket or ts - int(entry.get("typing_ticket_at", 0)) >= TYPING_TICKET_TTL:
                ctx = entry.get("context_token")
                if not ctx:
                    return
                cfg = self._api_call(
                    "POST",
                    "ilink/bot/getconfig",
                    {
                        "ilink_user_id": to_user_id,
                        "context_token": ctx,
                        "base_info": {"channel_version": CHANNEL_VERSION},
                    },
                    token=token,
                    timeout=15.0,
                )
                ticket = cfg.get("typing_ticket")
                if not ticket:
                    return
                entry["typing_ticket"] = ticket
                entry["typing_ticket_at"] = ts
                contacts[to_user_id] = entry
                self._save_contacts(contacts)
            self._api_call(
                "POST",
                "ilink/bot/sendtyping",
                {
                    "ilink_user_id": to_user_id,
                    "typing_ticket": ticket,
                    "status": 1 if start else 2,
                    "base_info": {"channel_version": CHANNEL_VERSION},
                },
                token=token,
                timeout=15.0,
            )
        except Exception:
            pass

    async def set_typing(self, to_user_id: str, *, active: bool) -> None:
        await asyncio.to_thread(self._set_typing_sync, to_user_id, active)

    # --- Long-Polling, Bind Claiming & Burst Merging --------------------------

    def _poll_round_sync(self) -> tuple[str, list[InboundChannelItem], str | None, list[str]]:
        session = self._load_session()
        token = str(session.get("bot_token") or "")
        if not token:
            return "no_token", [], None, []
        cursor = str(session.get("cursor") or "")
        try:
            data = self._api_call(
                "POST",
                "ilink/bot/getupdates",
                {"get_updates_buf": cursor, "base_info": {"channel_version": CHANNEL_VERSION}},
                token=token,
                timeout=40.0,
            )
        except Exception as error:
            self._last_error = f"{type(error).__name__}: {str(error)[:120]}"
            return "error", [], None, []

        self._last_poll_at = int(time.time())
        if data.get("code") == -14:
            expired = self._note_token_stale()
            return ("expired" if expired else "stale"), [], None, []
        if data.get("code", 0) == 0:
            self._clear_token_stale()
            self._last_error = None

        new_cursor = str(data.get("get_updates_buf") or cursor)
        fresh, new_ids = self._filter_seen(data.get("msgs") or [])
        if not fresh and new_cursor == cursor:
            return "ok", [], None, []

        primary_owner, owners = self._load_owners()
        bind_open = self.is_bind_window_open() and not owners
        contacts = self._load_contacts()
        contacts_dirty = False
        quote_cache: dict[str, dict[str, Any]] | None = None
        pending_quotes: dict[str, dict[str, Any]] = {}
        pending_svr: dict[str, str] = {}
        collected: list[InboundChannelItem] = []

        for raw_msg in fresh:
            msg_type = raw_msg.get("message_type")
            if msg_type is None:
                msg_type = raw_msg.get("msg_type")
            msg_id = str(raw_msg["message_id"]) if raw_msg.get("message_id") is not None else None
            if msg_type == 2:
                # Bot echo: cache text for future user quote lookups, never enqueue.
                parts = [
                    str((it.get("text_item") or {}).get("text", ""))
                    for it in (raw_msg.get("item_list") or [])
                    if it.get("type") == 1 and (it.get("text_item") or {}).get("text")
                ]
                if parts and msg_id:
                    pending_quotes[msg_id] = {"text": "\n".join(parts), "kind": "text", "from": "bot", "at": int(time.time())}
                continue
            if msg_type != 1:
                continue
            sender = str(raw_msg.get("from_user_id") or "").strip()
            if not sender:
                continue
            ctx = str(raw_msg.get("context_token") or "") or None

            if bind_open and not owners:
                # First sender inside the time-boxed bind window claims Ownership!
                owners = {sender}
                self._save_owners(sender, owners)
                self._bind_expires_at = None
                bind_open = False
                if ctx:
                    contacts.setdefault(sender, {}).update({"context_token": ctx, "updated_at": int(time.time())})
                    self._save_contacts(contacts)
                self._send_item_sync(
                    sender,
                    ctx,
                    {"type": 1, "text_item": {"text": WELCOME_BIND_TEXT}},
                    proactive=False,
                    idempotency_key=f"bind-welcome:{sender}:{msg_id or int(time.time())}",
                    quote_text=WELCOME_BIND_TEXT,
                )
                if self._on_state_change:
                    self._on_state_change()
                continue

            if sender not in owners:
                self._note_unknown_sender(sender)
                continue

            if ctx:
                contacts.setdefault(sender, {}).update({"context_token": ctx, "updated_at": int(time.time())})
                contacts_dirty = True

            cache_texts: list[str] = []
            cache_media: str | None = None
            for raw_item in raw_msg.get("item_list") or []:
                t = int(raw_item.get("type") or 0)
                kind = ITEM_TYPE_NAMES.get(t, "unknown")
                text_val = ""
                media_path: str | None = None
                media_err: str | None = None
                file_name: str | None = None

                if t == 1:
                    text_val = str((raw_item.get("text_item") or {}).get("text") or "")
                    if text_val:
                        cache_texts.append(text_val)
                elif t == 3:
                    text_val = str((raw_item.get("voice_item") or {}).get("text") or "")
                    if text_val:
                        cache_texts.append(text_val)
                    try:
                        media_path = self._download_media_sync(raw_item, t)
                        cache_media = media_path or cache_media
                    except Exception as error:
                        media_err = str(error)[:100]
                elif t in (2, 4, 5):
                    if t == 4:
                        file_name = str((raw_item.get("file_item") or {}).get("file_name") or "") or None
                    cache_texts.append(f"[{file_name or kind}]")
                    try:
                        media_path = self._download_media_sync(raw_item, t)
                        cache_media = media_path or cache_media
                        if not media_path:
                            media_err = "媒体下载失败"
                    except Exception as error:
                        media_err = str(error)[:100]
                else:
                    text_val = f"[未知消息类型 {t}]"

                quoted_text: str | None = None
                quoted_kind: str | None = None
                quoted_media: str | None = None
                ref_msg = raw_item.get("ref_msg")
                if isinstance(ref_msg, dict) and ref_msg:
                    ref_item = ref_msg.get("message_item") or {}
                    if ref_msg.get("svr_id") and ref_item.get("msg_id"):
                        pending_svr[str(ref_msg["svr_id"])] = str(ref_item["msg_id"])
                    if quote_cache is None:
                        quote_cache = self._load_quote_cache()
                    resolved = self._resolve_quote(quote_cache, pending_quotes, pending_svr, ref_msg)
                    if resolved:
                        quoted_text = resolved.get("text")
                        quoted_kind = resolved.get("kind")
                        quoted_media = resolved.get("media_path")
                    elif partial := ref_msg.get("partial_text"):
                        if isinstance(partial, dict):
                            frag = f"{partial.get('start', '')}…{partial.get('end', '')}".strip("…")
                            if frag:
                                quoted_text = frag

                collected.append(
                    InboundChannelItem(
                        channel=self.channel_id,
                        sender_id=sender,
                        message_id=msg_id,
                        context_token=ctx,
                        kind=kind,
                        text=text_val,
                        media_path=media_path,
                        file_name=file_name,
                        media_error=media_err,
                        quoted_text=quoted_text,
                        quoted_kind=quoted_kind,
                        quoted_media_path=quoted_media,
                        received_at=time.time(),
                    )
                )

            if (cache_texts or cache_media) and msg_id:
                q_entry: dict[str, Any] = {
                    "text": "\n".join(cache_texts),
                    "kind": "text",
                    "from": "user",
                    "at": int(time.time()),
                }
                if cache_media:
                    q_entry["media_path"] = cache_media
                pending_quotes[msg_id] = q_entry

        if pending_quotes or pending_svr:
            self._upsert_quote_cache(pending_quotes, pending_svr)
        if contacts_dirty:
            self._save_contacts(contacts)
        return "ok", collected, new_cursor, new_ids

    def _enqueue_durable_pending(self, items: list[InboundChannelItem]) -> None:
        if not items:
            return
        with self._lock:
            existing = self._read_json_dict(self.pending_file).get("items") or []
            merged = [
                *(existing if isinstance(existing, list) else []),
                *(item.model_dump(mode="json") for item in items),
            ]
            self._atomic_write_json(self.pending_file, {"items": merged[-200:]})

    def _pop_durable_pending(self) -> list[InboundChannelItem]:
        with self._lock:
            raw = self._read_json_dict(self.pending_file).get("items") or []
            if not raw:
                return []
            self._atomic_write_json(self.pending_file, {"items": []})
            return [InboundChannelItem.model_validate(x) for x in raw if isinstance(x, dict)]

    def _pending_count(self) -> int:
        raw = self._read_json_dict(self.pending_file).get("items")
        return len(raw) if isinstance(raw, list) else 0

    # --- Lifecycle & Async Loops ----------------------------------------------

    def set_inbound_handler(self, handler: InboundHandler) -> None:
        self._inbound_handler = handler

    def _should_poll(self) -> bool:
        if not self._running:
            return False
        cfg = self._read_config()
        if not cfg["enabled"]:
            return False
        session = self._load_session()
        if not session.get("bot_token") or session.get("token_expired"):
            return False
        _, owners = self._load_owners()
        return bool(owners) or self.is_bind_window_open()

    def _spawn_loops_on_event_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        if self._should_poll():
            if self._poll_task is None or self._poll_task.done():
                self._poll_task = loop.create_task(self._poll_loop(), name="wechat-ilink-poll")
            if self._flush_task is None or self._flush_task.done():
                self._flush_task = loop.create_task(self._burst_flush_loop(), name="wechat-ilink-flush")

    def _ensure_poll_loop(self) -> None:
        try:
            loop = asyncio.get_running_loop()
            self._spawn_loops_on_event_loop(loop)
            return
        except RuntimeError:
            pass
        stored = getattr(self, "_loop", None)
        if stored is not None and not stored.is_closed():
            stored.call_soon_threadsafe(self._spawn_loops_on_event_loop, stored)

    def start(self) -> None:
        self._running = True
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            self._loop = None
        recovered = self._pop_durable_pending()
        if recovered:
            self._burst_buffer.extend(recovered)
        self._ensure_poll_loop()
        if recovered:
            self._burst_event.set()

    async def shutdown(self) -> None:
        self._running = False
        self._burst_event.set()
        tasks = [t for t in (self._poll_task, self._flush_task) if t is not None]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._poll_task = None
        self._flush_task = None

    async def _poll_loop(self) -> None:
        backoff = 2.0
        while self._should_poll():
            try:
                state, items, new_cursor, new_ids = await asyncio.to_thread(self._poll_round_sync)
                if state == "ok":
                    backoff = 2.0
                    if items:
                        self._enqueue_durable_pending(items)
                        await asyncio.to_thread(self._commit_poll, new_cursor, new_ids)
                        await self.set_typing(items[-1].sender_id, active=True)
                        self._burst_buffer.extend(items)
                        self._burst_event.set()
                    elif new_cursor is not None or new_ids:
                        await asyncio.to_thread(self._commit_poll, new_cursor, new_ids)
                elif state == "expired":
                    break
                elif state in ("error", "stale"):
                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 1.8, 30.0)
                else:
                    await asyncio.sleep(2.0)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning("WeChat iLink poll error ({})", type(error).__name__)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 1.8, 30.0)

    async def _burst_flush_loop(self) -> None:
        while self._running:
            await self._burst_event.wait()
            self._burst_event.clear()
            if not self._running:
                return
            # Wait until no new messages arrive within burst_idle_seconds (burst coalescing).
            while self._running:
                idle_window = self._read_config()["burst_idle_seconds"]
                last_arrival = max((item.received_at for item in self._burst_buffer), default=0.0)
                remaining = (last_arrival + idle_window) - time.time()
                if remaining <= 0:
                    break
                try:
                    await asyncio.wait_for(self._burst_event.wait(), timeout=remaining)
                    self._burst_event.clear()
                except TimeoutError:
                    break

            if not self._burst_buffer or self._inbound_handler is None:
                continue
            items = list(self._burst_buffer)
            self._burst_buffer.clear()
            by_sender: dict[str, list[InboundChannelItem]] = {}
            for item in items:
                by_sender.setdefault(item.sender_id, []).append(item)

            for sender_id, group in by_sender.items():
                latest_ctx = next((it.context_token for it in reversed(group) if it.context_token), None)
                first_id = next((it.message_id for it in group if it.message_id), uid())
                batch = InboundChannelBatch(
                    channel=self.channel_id,
                    sender_id=sender_id,
                    context_token=latest_ctx,
                    first_message_id=first_id,
                    items=group,
                )
                try:
                    await self._inbound_handler(batch)
                except Exception as error:
                    logger.warning("WeChat inbound handler failed ({}): {}", type(error).__name__, error)
            self._pop_durable_pending()

    # --- Status & Health Diagnostics ------------------------------------------

    def status(self) -> WeChatILinkStatus:
        cfg = self._read_config()
        session = self._load_session()
        primary, owners = self._load_owners()
        authenticated = bool(session.get("bot_token")) and not bool(session.get("token_expired"))
        polling = self._poll_task is not None and not self._poll_task.done()
        return WeChatILinkStatus(
            enabled=cfg["enabled"],
            authenticated=authenticated,
            token_expired=bool(session.get("token_expired")),
            token_stale=self.stale_file.is_file(),
            login_at=session.get("login_at"),
            ilink_bot_id=session.get("ilink_bot_id") or None,
            owner_id=primary,
            owner_ids=sorted(owners),
            context_token_ready=bool(self.latest_context_token(primary)),
            bind_window_open=self.is_bind_window_open(),
            bind_expires_at=self._bind_expires_at if self.is_bind_window_open() else None,
            polling_active=polling,
            pending_count=self._pending_count() + len(self._burst_buffer),
            unknown_senders=self._list_unknown_senders(),
            last_poll_at=self._last_poll_at,
            last_error=self._last_error,
            burst_idle_seconds=cfg["burst_idle_seconds"],
        )

    def health(self, *, offline: bool = True) -> ChannelHealthView:
        st = self.status()
        warnings: list[str] = []
        problems: list[str] = []
        if not st.enabled:
            return ChannelHealthView(
                channel_id=self.channel_id,
                display_name=self.display_name,
                enabled=False,
                connected=False,
                authenticated=st.authenticated,
                owner_bound=bool(st.owner_ids),
                verdict="disabled",
                summary="已停用",
            )
        if st.token_expired:
            problems.append("登录授权已过期，请重新扫码")
        elif not st.authenticated:
            problems.append("尚未扫码登录")
        elif not st.owner_ids:
            if st.bind_window_open:
                warnings.append("等待微信发送首条消息完成 Owner 绑定")
            else:
                problems.append("尚未绑定 Owner 微信号")

        if st.token_stale:
            warnings.append("检测到瞬时令牌波动 (-14)，正在自动重试")
        if st.last_error:
            warnings.append(f"最近轮询异常：{st.last_error}")
        if st.authenticated and st.owner_id and not offline:
            ctx = self.latest_context_token(st.owner_id)
            token = str(self._load_session().get("bot_token") or "")
            if ctx and token:
                try:
                    probe = self._api_call(
                        "POST",
                        "ilink/bot/getconfig",
                        {
                            "ilink_user_id": st.owner_id,
                            "context_token": ctx,
                            "base_info": {"channel_version": CHANNEL_VERSION},
                        },
                        token=token,
                        timeout=12.0,
                    )
                    if probe.get("code") == -14:
                        problems.append("在线探活返回令牌已失效 (-14)")
                except Exception as error:
                    warnings.append(f"在线探活连接失败：{type(error).__name__}")

        verdict: Literal["ok", "warn", "bad", "disabled"] = (
            "bad" if problems else ("warn" if warnings else "ok")
        )
        summary = (
            problems[0]
            if problems
            else (warnings[0] if warnings else "在线运行中")
        )
        return ChannelHealthView(
            channel_id=self.channel_id,
            display_name=self.display_name,
            enabled=st.enabled,
            connected=st.polling_active and not problems,
            authenticated=st.authenticated,
            owner_bound=bool(st.owner_ids),
            verdict=verdict,
            summary=summary,
            warnings=warnings,
            problems=problems,
        )
