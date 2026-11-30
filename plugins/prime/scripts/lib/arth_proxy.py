#!/usr/bin/env python3
"""
arth_proxy.py — the W2 local model router.

Invoked ONLY via scripts/arth-proxy.sh. A plain process the user starts and
stops; nothing here installs a service, a login item or an env var.

One Claude Code session points ANTHROPIC_BASE_URL at this process. Per request,
by the body's `model`:

  claude-* / anything without a "/"   -> https://api.anthropic.com, request
      bytes and the client's OWN auth headers forwarded unchanged (API key or
      subscription OAuth token — never inspected, stored or logged).
  <provider>/<model id>               -> that provider's Anthropic-compatible
      Messages endpoint, IF the provider is admitted in the generated config
      (~/.arthai/proxy/config.json, the JSON twin of config.yaml). `model` is
      rewritten to the bare id, the client's Anthropic credentials are DROPPED
      and the provider credential — resolved BY NAME from the environment or
      ~/.arthai/.env at request time — is attached. Local runtimes: none.

No wire translation happens: every admitted provider serves the Anthropic
Messages API itself (verified live, docs/guides/open-models-with-claude-code.md).
One normalization applies on the provider path only: Claude Code places
`role: "system"` turns inside `messages` (hook output), which open-model chat
templates can reject outright — fold_inline_system() moves them into the
adjacent user turn as <system-reminder> text, Claude Code's own convention.

Contracts:
  LABEL TRUTH      every provider response body and every streamed
                   `message_start` carries the TRUE provider model id
                   (report_model_id), never a Claude alias; x-arth-upstream and
                   x-arth-model response headers say who answered.
  SUB-AGENTS ONLY  a provider model on a request WITHOUT x-claude-code-agent-id
                   (main loop, auto-mode safety classifier, background calls)
                   is re-pointed to the configured Claude pin, counted and
                   logged — remapping the `sonnet` alias must never move the
                   safety classifier off Claude. Opt out per request with
                   `x-arth-lane: whole-session` (eval arms), or --allow-main-loop.
  OUTAGE FALLBACK  transient route-around to the configured, admitted fallback
                   hosting — distinct from model-policy `fallback:` (deprecation).
                   Off per request with `x-arth-outage-fallback: off` (eval
                   arms: one hosting, never a silent reroute).
  NO SECRETS       log lines: method, path, model, upstream, status, duration,
                   bytes. Never bodies, prompts, headers or credentials.

Dependencies: python3 stdlib only (no PyYAML — the generator emits JSON).
"""

from __future__ import annotations

import argparse
import http.client
import json
import logging
import logging.handlers
import os
import re
import select
import socket
import ssl
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, unquote_plus, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lmstudio_state  # noqa: E402 — sibling module, stdlib only (LM Studio's state files)

VERSION = "0.1.0"

DEFAULT_PORT = 4000
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
ANTHROPIC_UPSTREAM = "https://api.anthropic.com"
MAX_BODY_BYTES = 64 * 1024 * 1024
CONNECT_TIMEOUT_S = 10.0
READ_TIMEOUT_S = 600.0          # Claude Code's own API_TIMEOUT_MS default
OUTAGE_COOLDOWN_S = 30.0
MAX_LEARNED_STRIPS = 3          # adaptive strip retries per request
# Claude Code aborts a stream that sends nothing for >= 300 s (stream idle
# timer; pings reset it). A local runtime sends 200 + SSE headers at once and
# then nothing while it reads the prompt: measured 2026-11-29, LM Studio
# 0.4.29 headers 0.01 s / first event 15.8 s for ~10k tokens on qwen3-4b, and
# >300 s for the ~37k-token Claude Code preamble on inkling-2-mini, which
# made the first cold turn fail twice. During upstream silence the proxy sends
# `event: ping` (an Anthropic stream event type) at event boundaries only.
SSE_PING_INTERVAL_S = 15.0
SSE_PING_FRAME = b'event: ping\ndata: {"type": "ping"}\n\n'

PROVIDER_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
# Strict-schema upstreams (Fireworks) name the offending top-level field.
EXTRA_FIELD_RE = re.compile(r"Extra inputs are not permitted, field: '([A-Za-z0-9_]+)'")

# RFC 7230 hop-by-hop headers — never forwarded in either direction.
HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "proxy-connection",
              "te", "trailer", "transfer-encoding", "upgrade", "host", "content-length"}
# The only request headers a PROVIDER upstream receives. Everything else —
# Authorization, x-api-key, cookies, session ids, stainless telemetry — stays here.
PROVIDER_FORWARD_HEADERS = {"anthropic-version", "anthropic-beta", "accept"}

TRANSIENT_STATUSES = {502, 503, 504}

# OAuth beta flag attached with an injected Anthropic credential (verified live, P0.8);
# override with --anthropic-oauth-beta.
ANTHROPIC_OAUTH_BETA = "oauth-2025-04-20"
# Methods + paths the proxy-held credential may be used on (verified live, P0.8: the
# paths Claude Code really calls); extend with --allow-anthropic-path.
ANTHROPIC_ALLOWED_PATHS = (("POST", "/v1/messages"), ("POST", "/v1/messages/count_tokens"), ("GET", "/v1/models"))
CANARY_FRAGMENT_LEN = 24        # sliding-window fragments of a canary value (stride 8)
CANARY_FRAGMENT_STRIDE = 8
REDACTION_MIN_LEN = 8
CANARY_MIN_LEN = 8              # shorter values would match innocent text; never armed
MAX_OBSERVED_JSON_BYTES = 16 * 1024 * 1024
MAX_OBSERVED_LINE_BYTES = 1024 * 1024
USAGE_FIELDS = (("input", "input_tokens"), ("output", "output_tokens"),
                ("cache_read", "cache_read_input_tokens"), ("cache_write", "cache_creation_input_tokens"))

# Ids written to the one-line request log (request_id, session_id): the only
# header values that are ever logged. Anything outside this alphabet becomes "_"
# (no spaces, no newlines, no key=value forging) and the length is bounded.
LOG_ID_MAX = 128
_LOG_ID_UNSAFE = re.compile(r"[^A-Za-z0-9._:\-]")
_UPSTREAM_ID_OK = re.compile(r"[A-Za-z0-9._:\-]{1,128}")   # an upstream request-id is trusted only if it fully matches
_LOG_MODEL_UNSAFE = re.compile(r"[^A-Za-z0-9._:/@+\-]")     # model ids keep "/" (provider/model) but never whitespace or "="
LOG_MODEL_MAX = 200
SESSION_HEADER = "x-claude-code-session-id"   # sent by Claude Code on every API request (observed live)

log = logging.getLogger("arth-proxy")


# ---------------------------------------------------------------------------
# Config (generated JSON twin) + credentials
# ---------------------------------------------------------------------------

class Config:
    """Hot-reloaded view of ~/.arthai/proxy/config.json. Missing or unreadable
    config = zero admitted providers; Claude pass-through keeps working."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._mtime = None
        self.loaded_at = None
        self.error = None
        self.providers: dict[str, dict] = {}
        self.claude_pin = None
        self.generated_at = None

    def refresh(self) -> None:
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            with self._lock:
                if self._mtime is not None or self.error is None:
                    self.providers, self.claude_pin, self._mtime = {}, None, None
                    self.error = f"config not found: {self.path}"
            return
        if mtime == self._mtime:
            return
        with self._lock:
            try:
                data = json.loads(self.path.read_text())
                providers = {}
                for p in data.get("providers", []):
                    wire = p.get("anthropic_wire") if isinstance(p, dict) else None
                    if not isinstance(wire, dict) or not p.get("name") or not wire.get("messages_url"):
                        continue   # not servable on the Anthropic wire — never admitted here
                    providers[p["name"]] = p
                self.providers = providers
                self.claude_pin = data.get("claude_pin")
                self.generated_at = data.get("generated_at")
                self.error = None
            except (OSError, ValueError, AttributeError) as exc:
                self.providers, self.claude_pin = {}, None
                self.error = f"config unreadable: {type(exc).__name__}"
            self._mtime = mtime
            self.loaded_at = time.time()

    def mtime_iso(self):
        return _iso(self._mtime) if self._mtime else None


def resolve_credential(auth_env: str | None, home: Path, secrets: dict | None = None):
    """Resolve a credential BY NAME at request time: the in-memory map handed over
    on --secrets-fd first (never os.environ for those names), then process env,
    then ~/.arthai/.env. The value is returned to the caller only — never logged."""
    if not auth_env:
        return None
    if secrets and auth_env in secrets:
        return secrets[auth_env] or None
    val = os.environ.get(auth_env)
    if val:
        return val
    dotenv = home / ".arthai" / ".env"
    try:
        text = dotenv.read_text()
    except OSError:
        return None
    pattern = re.compile(r"^\s*(?:export\s+)?" + re.escape(auth_env) + r"\s*=\s*(.*)$")
    for raw_line in text.splitlines():
        m = pattern.match(raw_line)
        if not m:
            continue
        v = m.group(1)
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
            v = v[1:-1]
        else:
            v = re.split(r"\s+#", v, maxsplit=1)[0].rstrip()
        if v:
            return v
    return None


def _iso(ts) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


# ---------------------------------------------------------------------------
# Shared state: counters + per-upstream health
# ---------------------------------------------------------------------------

class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.started_at = time.time()
        self.counters: dict[str, int] = {}
        self.upstreams: dict[str, dict] = {}
        self.down_until: dict[str, float] = {}
        self.learned_strips: dict[str, set] = {}
        self.boot_id = uuid.uuid4().hex                       # new on every process start
        self.active = 0                                       # in-flight non-/health requests
        self.upstream_models: dict[str, int] = {}             # "<provider>:<resolved id>" -> responses
        self.tokens_by_model: dict[str, dict] = {}            # "<provider>/<id>" | "<claude id>" -> usage

    def enter(self) -> None:
        with self.lock:
            self.active += 1

    def leave(self) -> None:
        with self.lock:
            self.active -= 1

    def record_usage(self, provider: str | None, fallback_model: str, tap: "UsageTap", dead: bool = False) -> None:
        """Count one answered request. `provider` None = Claude passthrough. The
        model is the one the UPSTREAM reported (captured before LABEL TRUTH).
        A response whose usage could not be read (unknown encoding, oversize,
        aborted, no usage block) bumps unparsed_responses."""
        if dead or not tap.seen:
            self.bump("unparsed_responses")
        if not (tap.model or tap.seen):
            return
        model = (tap.model or fallback_model or "unknown")[:LOG_MODEL_MAX]
        up_key = f"{provider or 'anthropic'}:{model}"
        tok_key = f"{provider}/{model}" if provider else model
        with self.lock:
            self.upstream_models[up_key] = self.upstream_models.get(up_key, 0) + 1
            row = self.tokens_by_model.setdefault(tok_key, {k: 0 for k, _ in USAGE_FIELDS})
            for k, _ in USAGE_FIELDS:
                row[k] += tap.usage[k]

    def bump(self, key: str, n: int = 1) -> None:
        with self.lock:
            self.counters[key] = self.counters.get(key, 0) + n

    def record(self, upstream: str, status, latency_ms: int, reason: str | None = None) -> None:
        with self.lock:
            self.upstreams[upstream] = {"last_status": status, "last_latency_ms": latency_ms,
                                        "last_at": _iso(time.time()), "last_error": reason}

    def mark_down(self, upstream: str) -> None:
        with self.lock:
            self.down_until[upstream] = time.time() + OUTAGE_COOLDOWN_S

    def is_down(self, upstream: str) -> bool:
        with self.lock:
            return self.down_until.get(upstream, 0) > time.time()

    def mark_up(self, upstream: str) -> None:
        with self.lock:
            self.down_until.pop(upstream, None)


# ---------------------------------------------------------------------------
# Errors in Anthropic shape
# ---------------------------------------------------------------------------

class ProxyError(Exception):
    def __init__(self, status: int, err_type: str, reason: str, message: str):
        super().__init__(message)
        self.status, self.err_type, self.reason, self.message = status, err_type, reason, message


class ClientGone(ConnectionResetError):
    """The CLIENT disconnected while the proxy waited on the upstream. A
    ConnectionResetError so the request handler's client-disconnect path
    handles it; never an upstream outage (no mark_down, no fallback)."""


class UpstreamTransient(Exception):
    """Connect failure / timeout before any response byte, or 502/503/504."""

    def __init__(self, reason: str, detail: str, status=None):
        super().__init__(detail)
        self.reason, self.detail, self.status = reason, detail, status


def log_id(value) -> str:
    """A header value made safe for the single-line request log; "-" when absent/empty."""
    if not isinstance(value, str) or not value.strip():
        return "-"
    return _LOG_ID_UNSAFE.sub("_", value.strip())[:LOG_ID_MAX]


def log_model(value) -> str:
    """The request body's `model` (client-controlled) made safe for the one-line log."""
    if not isinstance(value, str) or not value:
        return "-"
    return _LOG_MODEL_UNSAFE.sub("_", value)[:LOG_MODEL_MAX]


def valid_upstream_id(resp) -> str | None:
    """The upstream's `request-id` if it is present exactly once and well-formed, else None."""
    vals = resp.msg.get_all("request-id") or []
    if len(vals) == 1 and _UPSTREAM_ID_OK.fullmatch(vals[0]):
        return vals[0]
    return None


def anthropic_error_body(err_type: str, reason: str, message: str) -> bytes:
    return json.dumps({"type": "error",
                       "error": {"type": err_type, "message": f"[arth-proxy:{reason}] {message}"}}).encode()


def is_anthropic_error_shape(obj) -> bool:
    return (isinstance(obj, dict) and isinstance(obj.get("error"), dict)
            and isinstance(obj["error"].get("type"), str) and isinstance(obj["error"].get("message"), str)
            and obj.get("type") == "error")


# ---------------------------------------------------------------------------
# Upstream connections
# ---------------------------------------------------------------------------

def _as_blocks(content) -> list:
    if content is None:
        return []
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return list(content)


def _reminder_block(message: dict):
    """One <system-reminder> text block for a system turn, or None when it has
    nothing to say. Non-text blocks (images, tool results) cannot ride in a
    text reminder; they are named, never dropped silently."""
    blocks = _as_blocks(message.get("content"))
    text = "\n".join(b.get("text", "") for b in blocks
                     if isinstance(b, dict) and b.get("type") == "text" and b.get("text"))
    other = sum(1 for b in blocks if not (isinstance(b, dict) and b.get("type") == "text"))
    if other:
        text = (text + "\n" if text else "") + f"[{other} non-text block(s) omitted by arth-proxy]"
    if not text:
        return None
    return {"type": "text", "text": f"<system-reminder>\n{text}\n</system-reminder>"}


def _with_reminders(user_msg: dict, reminders: list, at_end: bool) -> dict:
    """Add reminder blocks to a user turn. Leading tool_result blocks stay
    first: Anthropic requires tool_result blocks to open the message that
    answers a tool_use, and text before them is a 400."""
    blocks = _as_blocks(user_msg.get("content"))
    if at_end:
        return {**user_msg, "content": blocks + reminders}
    k = 0
    while k < len(blocks) and isinstance(blocks[k], dict) and blocks[k].get("type") == "tool_result":
        k += 1
    return {**user_msg, "content": blocks[:k] + reminders + blocks[k:]}


def fold_inline_system(messages: list) -> tuple[list, int]:
    """Move `role: "system"` entries out of `messages` into a user turn as
    <system-reminder> text. Returns (messages, folded).

    Why: Claude Code sends hook output as a mid-conversation system turn, and
    chat templates reject it — measured live 2026-11-28 on qwen3.8-27b
    (LM Studio 0.4.29): the Claude Code-shaped request fails with HTTP 500
    "System message must be at the beginning", the same request folded this
    way streams a correct tool call.

    Placement, so roles still alternate and tool pairing is never broken:
      next turn is user      -> into that turn, after its leading tool_results
      next turn is assistant -> appended to the previous user turn (a new user
                                turn between assistant turns could split a
                                tool_use from its tool_result); with no earlier
                                user turn, it becomes the opening user turn
      it is the last turn    -> appended to a trailing user turn, else its own
                                user turn at the end
    Consecutive system turns travel together. Input is never mutated."""
    msgs = list(messages)
    out: list = []
    pending: list = []
    folded = 0

    def last_user_index():
        for j in range(len(out) - 1, -1, -1):
            if isinstance(out[j], dict) and out[j].get("role") == "user":
                return j
        return None

    for i, m in enumerate(msgs):
        if isinstance(m, dict) and m.get("role") == "system":
            folded += 1
            block = _reminder_block(m)
            if block is not None:
                pending.append(block)
            nxt = msgs[i + 1] if i + 1 < len(msgs) else None
            nxt_role = nxt.get("role") if isinstance(nxt, dict) else None
            if nxt_role in ("user", "system") or not pending:
                continue
            if nxt_role is None:            # last turn
                prev = out[-1] if out and isinstance(out[-1], dict) else {}
                if prev.get("role") == "user":
                    out[-1] = _with_reminders(out[-1], pending, at_end=True)
                elif (prev.get("role") == "assistant" and last_user_index() is not None and any(
                        isinstance(b, dict) and b.get("type") == "tool_use" for b in _as_blocks(prev.get("content")))):
                    # A user turn here must carry the tool_result: never answer a tool_use with text only.
                    j = last_user_index()
                    out[j] = _with_reminders(out[j], pending, at_end=True)
                else:
                    out.append({"role": "user", "content": pending})
                pending = []
                continue
            j = last_user_index()           # next is assistant
            if j is not None:
                out[j] = _with_reminders(out[j], pending, at_end=True)
            else:
                out.append({"role": "user", "content": pending})
            pending = []
            continue
        if pending and isinstance(m, dict) and m.get("role") == "user":
            m = _with_reminders(m, pending, at_end=False)
            pending = []
        out.append(m)
    return out, folded


def open_upstream(url: str):
    """Returns (connection, request_target). TLS verified with the system store."""
    parts = urlsplit(url)
    target = parts.path or "/"
    if parts.query:
        target += "?" + parts.query
    port = parts.port
    if parts.scheme == "https":
        conn = http.client.HTTPSConnection(parts.hostname, port or 443, timeout=CONNECT_TIMEOUT_S,
                                           context=ssl.create_default_context())
    elif parts.scheme == "http":
        conn = http.client.HTTPConnection(parts.hostname, port or 80, timeout=CONNECT_TIMEOUT_S)
    else:
        raise ProxyError(500, "api_error", "bad_upstream_url", f"unsupported upstream scheme {parts.scheme!r}")
    return conn, target


class DisconnectWatcher(threading.Thread):
    """Propagates a client disconnect upstream: while a response is being
    relayed, a closed client socket shuts the upstream socket down so the
    provider stops generating (and billing)."""

    def __init__(self, client_sock, conn):
        super().__init__(daemon=True)
        self.client_sock, self.conn = client_sock, conn
        self.stop = threading.Event()
        self.fired = False
        # halt() wakes the select at once: stop+join used to wait out the
        # 0.25 s poll, which put ~250 ms in front of EVERY proxied request's
        # first byte (measured 2026-11-29: median 255 ms vs 0.4 ms on main).
        self._wake_r, self._wake_w = socket.socketpair()

    def halt(self):
        self.stop.set()
        try:
            self._wake_w.send(b"x")
        except OSError:
            pass

    def run(self):
        try:
            while not self.stop.is_set():
                try:
                    readable, _, _ = select.select([self.client_sock, self._wake_r], [], [], 0.25)
                    if self.stop.is_set():
                        return
                    if self.client_sock not in readable:
                        continue
                    if self.client_sock.recv(1, socket.MSG_PEEK) == b"":
                        self.fired = True
                        self._abort()
                        return
                    self.stop.wait(0.25)   # pipelined bytes, not a disconnect; halt() wakes this
                except (OSError, ValueError):
                    if self.stop.is_set():
                        return
                    self.fired = True
                    self._abort()
                    return
        finally:
            for sock in (self._wake_r, self._wake_w):
                try:
                    sock.close()
                except OSError:
                    pass

    def _abort(self):
        try:
            if self.conn.sock is not None:
                self.conn.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.conn.close()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Outbound tripwire + usage observation
# ---------------------------------------------------------------------------

class CanaryMatcher:
    """Defence-in-depth tripwire for the PROVIDER path (AD-6). It is NOT a scanner and NOT the
    control that keeps a token out of a cell (that is the proxy-held credential, AD-11).

    CAUGHT, exactly:
      * a canary value in any of these forms anywhere in the re-serialized request body, in the
        forwarded request headers, or in the request target (path and query, raw and
        percent-decoded): raw bytes; standard and URL-safe base64 at all three byte alignments;
        hex (either case); percent-encoded (quoted, and every byte as %XX in either case); any
        24-char window of the raw value (stride 8, plus the tail window), so a slice of 32 or
        more characters of a value is always caught;
      * a value split across JSON \\uXXXX escapes (the body is decoded and re-serialized, so
        escapes are normalised away);
      * a value split across ADJACENT JSON string values (all decoded string values joined in
        document order; dict KEYS and the structural values of "type"/"role" are left out of the join).
    NOT CAUGHT, by design: a value split across NON-adjacent strings (anything with another
    string value between the pieces), a value split across keys, double encodings, reversed or
    otherwise transformed strings, and anything a model can compute from the value.
    A hit refuses the request (403 credential_in_body) before anything is forwarded."""

    def __init__(self, values):
        import base64   # function-local: suite 80 pins the module-level import list
        from urllib.parse import quote
        needles = []
        self.count = len(values)
        for value in values:
            raw = value.encode()
            needles.append(raw)
            needles += [raw.hex().encode(), raw.hex().upper().encode(), quote(value, safe="").encode(),
                        "".join(f"%{b:02x}" for b in raw).encode(), "".join(f"%{b:02X}" for b in raw).encode()]
            if len(raw) > CANARY_FRAGMENT_LEN:
                starts = list(range(0, len(raw) - CANARY_FRAGMENT_LEN + 1, CANARY_FRAGMENT_STRIDE))
                if starts[-1] != len(raw) - CANARY_FRAGMENT_LEN:
                    starts.append(len(raw) - CANARY_FRAGMENT_LEN)
                needles += [raw[i:i + CANARY_FRAGMENT_LEN] for i in starts]
            for enc in (base64.b64encode, base64.urlsafe_b64encode):
                for k in range(3):
                    text = enc(b"\0" * k + raw).decode().rstrip("=")
                    # only the characters fully determined by the token's own bytes
                    seg = text[(8 * k + 5) // 6:(8 * (k + len(raw))) // 6]
                    if len(seg) >= CANARY_MIN_LEN:
                        needles.append(seg.encode())
        self.needles = list(dict.fromkeys(needles))

    def _hit(self, haystacks) -> bool:
        return any(n in h for h in haystacks for n in self.needles)

    def hit_text(self, text: str) -> bool:
        """True when `text` (raw or percent-decoded) carries a canary: used to keep one out of the log."""
        return self._hit([t.encode() for t in (text, unquote(text), unquote_plus(text))])

    def scan(self, body_obj, extra_text) -> bool:
        """True when a canary is present in the request that WOULD be sent."""
        # Decoded string VALUES in document order (keys are covered by the wire check). Structural enums ("type", "role")
        # are left out so a token split across adjacent content blocks still joins.
        strings, stack = [], [(body_obj, False)]
        while stack:
            o, structural = stack.pop()
            if isinstance(o, str):
                if not structural:
                    strings.append(o)
            elif isinstance(o, dict):
                for k, v in reversed(list(o.items())):
                    stack.append((v, k in ("type", "role")))
            elif isinstance(o, list):
                stack.extend((x, False) for x in reversed(o))
        wire = json.dumps(body_obj, ensure_ascii=False, separators=(",", ":")).encode()
        joined = "".join(strings).encode()
        return self._hit([wire, joined] + [t.encode() for t in extra_text])


class UsageTap:
    """Per-request usage + upstream-reported model. Counts are cumulative in
    the Anthropic stream (message_delta), so the largest value seen wins."""

    def __init__(self):
        self.model = None
        self.seen = False
        self.usage = {k: 0 for k, _ in USAGE_FIELDS}

    def _usage(self, u) -> None:
        if not isinstance(u, dict):
            return
        for k, src in USAGE_FIELDS:
            v = u.get(src)
            if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
                self.seen = True
                self.usage[k] = max(self.usage[k], v)

    def _model(self, m) -> None:
        if isinstance(m, str) and m and self.model is None:
            self.model = m

    def feed_json(self, obj) -> None:
        if isinstance(obj, dict):
            self._model(obj.get("model"))
            self._usage(obj.get("usage"))

    def feed_event(self, obj) -> None:
        if not isinstance(obj, dict):
            return
        if obj.get("type") == "message_start" and isinstance(obj.get("message"), dict):
            self._model(obj["message"].get("model"))
            self._usage(obj["message"].get("usage"))
        elif obj.get("type") == "message_delta":
            self._usage(obj.get("usage"))

    def feed_line(self, line: bytes) -> None:
        try:
            self.feed_event(json.loads(line[5:].strip()))
        except ValueError:
            pass


class RawUsageObserver:
    """Read-only tee on the Claude passthrough: parses usage out of the bytes
    that are relayed (gzip decoded on a copy), never alters them. A body it
    cannot read (br/zstd, oversize) is simply not counted."""

    def __init__(self, content_encoding: str, sse: bool, fallback_model: str):
        self.tap, self.sse, self.fallback_model = UsageTap(), sse, fallback_model
        self.buf, self.dead, self.dec = b"", False, None
        enc = (content_encoding or "").strip().lower()
        if enc in ("gzip", "x-gzip"):
            import zlib   # function-local: suite 80 pins the module-level import list
            self.dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
        elif enc not in ("", "identity"):
            self.dead = True

    def feed(self, chunk: bytes) -> None:
        if self.dead:
            return
        try:
            data = self.dec.decompress(chunk) if self.dec else chunk
            self.buf += data
            if self.sse:
                *lines, self.buf = self.buf.split(b"\n")
                for line in lines:
                    if line.startswith(b"data:") and (b"message_start" in line or b"message_delta" in line):
                        self.tap.feed_line(line.rstrip(b"\r"))
            if len(self.buf) > (MAX_OBSERVED_LINE_BYTES if self.sse else MAX_OBSERVED_JSON_BYTES):
                self.dead = True
        except Exception:   # an observer must never break the relay
            self.dead = True

    def finish(self) -> None:
        if self.dead or self.sse:
            return
        try:
            if self.dec:
                self.buf += self.dec.flush()
            self.tap.feed_json(json.loads(self.buf))
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Request handler
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"arth-proxy/{VERSION}"
    sys_version = ""

    # -- plumbing -----------------------------------------------------------

    def _log_path(self, path: str) -> str:
        """The request path as it may be logged: never one that carries a canary value."""
        return "[canary-redacted]" if self.app.canary is not None and self.app.canary.hit_text(path) else path

    def log_message(self, fmt, *args):   # silence the stdlib access log (it would log raw request lines)
        return

    @property
    def app(self) -> "App":
        return self.server.app   # type: ignore[attr-defined]

    def _read_body(self) -> bytes:
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in te:
            chunks, total = [], 0
            while True:
                size_line = self.rfile.readline(65537).strip()
                size = int(size_line.split(b";", 1)[0] or b"0", 16)
                if size == 0:
                    while self.rfile.readline(65537) not in (b"\r\n", b"\n", b""):
                        pass
                    break
                total += size
                if total > MAX_BODY_BYTES:
                    raise ProxyError(413, "request_too_large", "body_too_large", "request body exceeds the router limit")
                chunks.append(self.rfile.read(size))
                self.rfile.readline(65537)
            return b"".join(chunks)
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY_BYTES:
            raise ProxyError(413, "request_too_large", "body_too_large", "request body exceeds the router limit")
        return self.rfile.read(length) if length else b""

    def _send(self, status: int, body: bytes, headers: dict | None = None, ctype="application/json") -> int:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        return len(body)

    def _send_error(self, err: ProxyError, extra: dict | None = None) -> int:
        headers = {"x-arth-error-reason": err.reason}
        headers.update(extra or {})
        return self._send(err.status, anthropic_error_body(err.err_type, err.reason, err.message), headers)

    # -- entry points -------------------------------------------------------

    def do_GET(self):
        self._entry()

    def do_POST(self):
        self._entry()

    def do_HEAD(self):
        self._entry()

    def do_PUT(self):
        self._entry()

    def do_DELETE(self):
        self._entry()

    def do_OPTIONS(self):
        self._entry()

    def _entry(self):
        started = time.monotonic()
        path = urlsplit(self.path).path
        meta = {"model": "-", "upstream": "-", "status": 0, "bytes_in": 0, "bytes_out": 0, "flags": [], "provider_path": False,
                "request_id": "-", "session_id": log_id(self.headers.get(SESSION_HEADER))}
        counted = False
        try:
            self._guard_browser()
            if self.command == "GET" and path == "/health":
                meta["upstream"] = "self"
                body = json.dumps(self.app.health(), indent=2).encode()
                meta["status"], meta["bytes_out"] = 200, self._send(200, body)
                return
            if self.command == "GET" and path == "/health/line":
                # One text line for the session briefing (hooks/session-bootstrap.sh, <=1 s budget).
                meta["upstream"] = "self"
                query = dict(q.split("=", 1) for q in urlsplit(self.path).query.split("&") if "=" in q)
                line = self.app.health_line(query.get("provider", ""))
                meta["status"], meta["bytes_out"] = 200, self._send(200, (line + "\n").encode(), ctype="text/plain; charset=utf-8")
                return
            self.app.state.enter()      # /health reads are not "active": the runner polls it for 0
            counted = True
            body = self._read_body()
            meta["bytes_in"] = len(body)
            if self.command == "POST" and path in ("/v1/messages", "/v1/messages/count_tokens"):
                self._route_messages(path, body, meta)
            else:
                self._passthrough_anthropic(body, meta)
        except ProxyError as err:
            meta["status"] = err.status
            meta["flags"].append(f"error={err.reason}")
            try:
                extra = {"x-arth-upstream": meta["upstream"]}
                if meta["provider_path"]:   # proxy-raised errors on a provider request carry an id too
                    extra["request-id"] = self._mint_if_unset(meta)
                meta["bytes_out"] = self._send_error(err, extra)
            except OSError:
                pass
        except (BrokenPipeError, ConnectionResetError):
            meta["flags"].append("client_disconnected")
            self.close_connection = True
        except Exception as exc:   # last resort — never a stack trace with payloads in the log
            meta["status"] = 500
            meta["flags"].append(f"error=internal:{type(exc).__name__}")
            self.close_connection = True
            try:
                self._send_error(ProxyError(500, "api_error", "internal", f"router error ({type(exc).__name__})"),
                                 {"request-id": self._mint_if_unset(meta)} if meta["provider_path"] else None)
            except OSError:
                pass
        finally:
            self.app.state.bump("requests")
            log.info("%s %s model=%s upstream=%s status=%s duration_ms=%d bytes_in=%d bytes_out=%d request_id=%s session_id=%s%s",
                     self.command, self._log_path(path), log_model(meta["model"]), meta["upstream"], meta["status"],
                     int((time.monotonic() - started) * 1000), meta["bytes_in"], meta["bytes_out"],
                     meta["request_id"], meta["session_id"],
                     (" " + " ".join(meta["flags"])) if meta["flags"] else "")
            if counted:     # last: active_requests == 0 means counters and log line are final
                self.app.state.leave()

    def _guard_browser(self):
        """Loopback is not a trust boundary against the user's own browser: a
        web page can POST to 127.0.0.1. Claude Code never sends Origin, and
        always addresses the router by a loopback Host."""
        if self.headers.get("Origin"):
            raise ProxyError(403, "permission_error", "browser_origin_refused",
                             "requests carrying an Origin header are refused")
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
        if host and host not in LOOPBACK_HOSTS:
            raise ProxyError(403, "permission_error", "non_loopback_host",
                             "the router only answers to a loopback Host header")

    # -- routing --------------------------------------------------------------

    def _route_messages(self, path: str, body: bytes, meta: dict):
        try:
            parsed = json.loads(body) if body else None
        except ValueError:
            parsed = None
        model = parsed.get("model") if isinstance(parsed, dict) else None
        if not isinstance(model, str) or "/" not in model:
            meta["model"] = model if isinstance(model, str) else "-"
            return self._passthrough_anthropic(body, meta)   # Claude (or malformed — Anthropic answers it)

        meta["model"] = model
        meta["provider_path"] = True
        provider_name, bare_id = model.split("/", 1)
        self.app.config.refresh()
        provider = self.app.config.providers.get(provider_name)
        if provider is None:
            known = ", ".join(sorted(self.app.config.providers)) or "none"
            raise ProxyError(400, "invalid_request_error", "provider_not_admitted",
                             f"provider {provider_name!r} is not admitted in {self.app.config.path} "
                             f"(admitted: {known}). Probe it, then regenerate: "
                             f"scripts/provider-registry.sh probe {provider_name} && scripts/provider-registry.sh generate")
        model_row = next((m for m in provider.get("models", []) if m.get("id") == bare_id), None)
        if model_row is None:
            ids = ", ".join(m.get("id", "?") for m in provider.get("models", []))
            raise ProxyError(400, "invalid_request_error", "model_not_admitted",
                             f"model {bare_id!r} is not listed for provider {provider_name!r} (listed: {ids})")

        lane = (self.headers.get("x-arth-lane") or "").strip().lower()
        is_subagent = bool(self.headers.get("x-claude-code-agent-id"))
        if self.app.subagents_only and not is_subagent and lane != "whole-session":
            return self._repoint_to_claude(parsed, meta)

        if path.endswith("/count_tokens") and not (provider.get("anthropic_wire") or {}).get("count_tokens"):
            meta["upstream"] = provider_name
            raise ProxyError(404, "not_found_error", "count_tokens_unsupported",
                             f"{provider_name} does not serve /v1/messages/count_tokens; "
                             "Claude Code falls back to a character-based estimate")

        self._forward_provider(path, parsed, provider, model_row, meta)

    def _repoint_to_claude(self, parsed: dict, meta: dict):
        pin = self.app.config.claude_pin
        if not pin:
            raise ProxyError(400, "invalid_request_error", "no_claude_pin",
                             "a provider model arrived without x-claude-code-agent-id and the config has no "
                             "claude_pin to re-point it to — regenerate: scripts/provider-registry.sh generate")
        parsed = dict(parsed)
        parsed["model"] = pin
        self.app.state.bump("guard_main_loop_repoint")
        meta["flags"].append(f"guard=main_loop_repoint:{pin}")
        body = json.dumps(parsed, ensure_ascii=False, separators=(",", ":")).encode()
        self._passthrough_anthropic(body, meta, extra_response_headers={"x-arth-guard": "main-loop-repoint"},
                                    model_label=pin)

    # -- Anthropic: byte-for-byte ---------------------------------------------

    def _passthrough_anthropic(self, body: bytes, meta: dict, extra_response_headers=None, model_label=None):
        if self.app.anthropic_credential:
            req_path = urlsplit(self.path).path          # the path only: never the query or body
            # Only an origin-form target is forwarded: no absolute-form, no scheme-relative, no fragment.
            if (not self.path.startswith("/") or self.path.startswith("//") or "#" in self.path
                    or (self.command, req_path) not in self.app.allowed_anthropic):
                self.app.state.bump("refused_paths")
                meta["flags"].append("refused_path=" + log_model(self._log_path(req_path)))
                raise ProxyError(403, "permission_error", "path_not_allowed",
                                 "the proxy-held credential is not used on this method and path")
        meta["upstream"] = "anthropic"
        # x-arth-* are this router's own controls (lane, outage fallback):
        # never Anthropic's business, so they stop here.
        headers = [(k, v) for k, v in self.headers.items()
                   if k.lower() not in HOP_BY_HOP and not k.lower().startswith("x-arth-")]
        if self.app.anthropic_credential:
            # Proxy-held credential: the client's own auth (or the placeholder) is
            # dropped; client anthropic-beta values are kept and the OAuth flag added.
            betas, kept = [], []
            for k, v in headers:
                if k.lower() in ("authorization", "x-api-key", "accept-encoding"):
                    continue
                if k.lower() == "anthropic-beta":
                    betas += [b.strip() for b in v.split(",") if b.strip()]
                    continue
                kept.append((k, v))
            if self.app.oauth_beta and self.app.oauth_beta not in betas:
                betas.append(self.app.oauth_beta)
            # gzip or identity only, so the usage tee can always read the response; gzip is
            # offered only when the client itself accepts it (it never gets an encoding it did not ask for)
            headers = kept + ([("anthropic-beta", ",".join(betas))] if betas else []) \
                + [("Authorization", "Bearer " + self.app.anthropic_credential), ("Accept-Encoding", "gzip, identity" if _accepts_gzip(self.headers.get("Accept-Encoding")) else "identity")]
        conn, _ = open_upstream(self.app.anthropic_upstream)
        target = self.path
        if self.app.anthropic_credential:       # rebuilt from the validated path + query only
            query = urlsplit(self.path).query
            target = req_path + ("?" + query if query else "")
        headers.append(("Host", urlsplit(self.app.anthropic_upstream).netloc))
        started = time.monotonic()
        try:
            resp = self._send_upstream(conn, self.command, target, headers, body)
        except UpstreamTransient as exc:
            self.app.state.record("anthropic", None, int((time.monotonic() - started) * 1000), exc.reason)
            raise ProxyError(502, "api_error", exc.reason, f"could not reach {self.app.anthropic_upstream}: {exc.detail}")
        self.app.state.record("anthropic", resp.status, int((time.monotonic() - started) * 1000))
        out_headers = {"x-arth-upstream": "anthropic", "x-arth-model": model_label or meta["model"]}
        out_headers.update(extra_response_headers or {})
        meta["status"] = resp.status
        # Log copy only: the response headers stay byte-identical to the upstream's.
        up = valid_upstream_id(resp)
        meta["request_id"] = up or "-"
        if up is None and resp.msg.get_all("request-id"):
            meta["flags"].append("upstream_request_id_rejected=1")
        observer = None
        if resp.status == 200 and self.command == "POST" and urlsplit(self.path).path == "/v1/messages":
            observer = RawUsageObserver(resp.getheader("Content-Encoding") or "",
                                        "text/event-stream" in (resp.getheader("Content-Type") or "").lower(),
                                        model_label or meta["model"])
        meta["bytes_out"] = self._relay_raw(conn, resp, out_headers, observer)

    # -- Provider: rewrite, swap credential, relay with label truth ------------

    def _forward_provider(self, path: str, parsed: dict, provider: dict, model_row: dict, meta: dict):
        state = self.app.state
        chain = [(provider, model_row)]
        fb_name = provider.get("outage_fallback")
        # Per-request opt-out (eval arms measure ONE hosting): a transient
        # outage then fails the request instead of rerouting it.
        no_fb = (self.headers.get("x-arth-outage-fallback") or "").strip().lower() == "off"
        fb = self.app.config.providers.get(fb_name) if (fb_name and not no_fb) else None
        if no_fb and fb_name:
            meta["flags"].append("outage_fallback=off")
        if fb is not None:
            chain.append((fb, _fallback_model(fb, model_row)))
        if len(chain) == 2 and state.is_down(provider["name"]):
            chain = chain[1:] + chain[:1]      # cooldown: fallback first, primary as the retry

        last: UpstreamTransient | None = None
        for idx, (prov, row) in enumerate(chain):
            try:
                self._forward_once(path, parsed, prov, row, meta,
                                   fallback_from=provider["name"] if prov is not provider else None)
                state.mark_up(prov["name"])
                return
            except UpstreamTransient as exc:
                last = exc
                state.mark_down(prov["name"])
                state.record(prov["name"], exc.status, 0, exc.reason)
                if idx + 1 < len(chain):
                    state.bump("outage_fallback")
                    meta["flags"].append(f"outage={prov['name']}:{exc.reason}")
        assert last is not None
        meta["upstream"] = chain[-1][0]["name"]
        raise ProxyError(502 if last.status is None else last.status, "api_error", last.reason,
                         f"{chain[-1][0]['name']}: {last.detail}"
                         + ("" if fb is not None else
                            " (outage fallback disabled by x-arth-outage-fallback: off)" if no_fb and fb_name
                            else " (no admitted outage_fallback configured)"))

    def _forward_once(self, path, parsed, prov, row, meta, fallback_from):
        name = prov["name"]
        wire = prov.get("anthropic_wire") or {}
        meta["upstream"] = name
        true_id = row.get("report_model_id") or row["id"]

        out = dict(parsed)
        out["model"] = row["id"]
        strips = list(wire.get("strip_fields") or []) + sorted(self.app.state.learned_strips.get(name, ()))
        stripped = [f for f in dict.fromkeys(strips) if out.pop(f, None) is not None]
        if isinstance(out.get("messages"), list):
            out["messages"], folded = fold_inline_system(out["messages"])
            if folded:
                self.app.state.bump(f"inline_system_folded:{name}")
                meta["flags"].append(f"inline_system_folded={folded}")

        headers = [(k, v) for k, v in self.headers.items() if k.lower() in PROVIDER_FORWARD_HEADERS]
        target_text = [self.path, unquote(self.path), unquote_plus(self.path)]   # path + query, raw and decoded
        if self.app.canary is not None and self.app.canary.scan(out, [v for _, v in headers] + target_text):
            self.app.state.bump("outbound_blocked")
            meta["flags"].append("blocked=credential_in_body")
            raise ProxyError(403, "permission_error", "credential_in_body",
                             "a protected credential was found in the outbound request; nothing was forwarded")
        headers += [("Content-Type", "application/json"), ("Accept-Encoding", "identity"),
                    ("User-Agent", f"arth-proxy/{VERSION}")]
        auth_env = prov.get("auth_env")
        cred = None
        if auth_env:
            cred = resolve_credential(auth_env, self.app.home, self.app.provider_keys)
            if not cred:
                raise ProxyError(401, "authentication_error", "provider_credential_missing",
                                 f"{auth_env} is not set (checked the environment and ~/.arthai/.env) — "
                                 f"store it with: scripts/arth-keys.sh set {auth_env}")
            if wire.get("auth_header", "x-api-key") == "bearer":
                headers.append(("Authorization", "Bearer " + cred))
            else:
                headers.append(("x-api-key", cred))

        url = wire["messages_url"].rstrip("/") + ("/count_tokens" if path.endswith("/count_tokens") else "")
        # With the tripwire armed the client's query is NOT forwarded (a provider wire URL needs none, and it
        # was scanned above anyway). Unarmed, today's behaviour stays byte-identical (suite 80: ?beta=true).
        query = urlsplit(self.path).query
        if query and self.app.canary is None:
            url += "?" + query

        for _attempt in range(MAX_LEARNED_STRIPS + 1):
            body = json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode()
            conn, target = open_upstream(url)
            started = time.monotonic()
            resp = self._send_upstream(conn, "POST", target, headers + [("Host", urlsplit(url).netloc)], body)
            latency = int((time.monotonic() - started) * 1000)
            if resp.status in TRANSIENT_STATUSES:
                resp.read()
                conn.close()
                raise UpstreamTransient(f"upstream_http_{resp.status}", f"HTTP {resp.status}", resp.status)
            if resp.status == 400:
                raw = resp.read()
                conn.close()
                m = EXTRA_FIELD_RE.search(raw.decode(errors="replace"))
                field = m.group(1) if m else None
                if field and field in out and field not in ("model", "messages", "max_tokens"):
                    # The upstream itself proved the field must go. Remember it, count it, say so.
                    out.pop(field)
                    stripped.append(field)
                    with self.app.state.lock:
                        self.app.state.learned_strips.setdefault(name, set()).add(field)
                    self.app.state.bump(f"learned_strip:{name}:{field}")
                    continue
                self.app.state.record(name, 400, latency, "upstream_http_400")
                self._count_strips(name, stripped, meta)
                meta["status"] = 400
                err_headers = {"x-arth-upstream": name, "x-arth-model": true_id,
                               "request-id": self._provider_request_id(resp, meta)}
                meta["bytes_out"] = self._send_provider_error(400, raw, name, true_id, err_headers, (cred,))
                return
            break
        else:
            raise ProxyError(400, "invalid_request_error", "strip_retries_exhausted",
                             f"{name} kept rejecting request fields after {MAX_LEARNED_STRIPS} adaptive strips "
                             f"({', '.join(stripped)})")

        self.app.state.record(name, resp.status, latency)
        self._count_strips(name, stripped, meta)
        resp_headers = {"x-arth-upstream": name, "x-arth-model": true_id,
                        "request-id": self._provider_request_id(resp, meta)}
        if stripped:
            resp_headers["x-arth-stripped"] = ",".join(stripped)
        if fallback_from:
            resp_headers["x-arth-outage-fallback-from"] = fallback_from
            meta["flags"].append(f"fallback_from={fallback_from}")
        for h in ("retry-after", "x-should-retry"):
            if resp.getheader(h):
                resp_headers[h] = resp.getheader(h)
        meta["model"] = f"{name}/{true_id}"
        meta["status"] = resp.status

        if resp.status >= 400:
            raw = resp.read()
            conn.close()
            meta["bytes_out"] = self._send_provider_error(resp.status, raw, name, true_id, resp_headers, (cred,))
            return
        ctype = (resp.getheader("Content-Type") or "").lower()
        tap = None if path.endswith("/count_tokens") else UsageTap()
        try:
            self._relay_provider_ok(conn, resp, resp_headers, ctype, true_id, meta, tap, (cred,))
        finally:
            if tap is not None:
                self.app.state.record_usage(name, row["id"], tap)

    def _relay_provider_ok(self, conn, resp, resp_headers, ctype, true_id, meta, tap, secrets=()):
        if "text/event-stream" in ctype:
            meta["bytes_out"] = self._relay_sse(conn, resp, resp_headers, true_id, tap, secrets)
        else:
            watcher = DisconnectWatcher(self.connection, conn)   # a non-streamed generation can run long too
            watcher.start()
            try:
                raw = resp.read()
            except (OSError, http.client.HTTPException, ValueError, AttributeError) as exc:
                self.close_connection = True
                if not watcher.fired and isinstance(exc, (ValueError, AttributeError)):
                    raise   # not the disconnect teardown race: a real bug, keep it loud
                if watcher.fired:
                    self.app.state.bump("client_disconnects")
                    meta["flags"].append("client_disconnected")
                    return
                raise UpstreamTransient("upstream_read_failed", "connection lost while reading the response")
            finally:
                watcher.stop.set()
                conn.close()
            meta["bytes_out"] = self._send(resp.status, self._redact(_label_json(raw, true_id, tap), secrets), resp_headers,
                                           ctype=resp.getheader("Content-Type") or "application/json")

    def _provider_request_id(self, resp, meta) -> str:
        """A well-formed upstream `request-id` (present exactly once) is passed through
        unchanged and never overwritten. Absent or malformed (folded, control bytes, too
        long, duplicated) it is treated as absent and the router mints req_arth_<uuid4 hex>.
        The returned id goes in the response header before any streaming starts."""
        rid = valid_upstream_id(resp)
        if rid is None:
            if resp.msg.get_all("request-id"):
                meta["flags"].append("upstream_request_id_rejected=1")
            rid = "req_arth_" + uuid.uuid4().hex
        meta["request_id"] = rid
        return rid

    def _mint_if_unset(self, meta) -> str:
        if meta["request_id"] == "-":
            meta["request_id"] = "req_arth_" + uuid.uuid4().hex
        return meta["request_id"]

    def _count_strips(self, name, stripped, meta):
        for f in stripped:
            self.app.state.bump(f"stripped:{name}:{f}")
        if stripped:
            meta["flags"].append("stripped=" + ",".join(stripped))

    def _redact(self, raw: bytes, extra=()) -> bytes:
        """Strip every protected value (canaries in all forms, the injected
        credential, provider keys, this request's key) out of an upstream error
        body before it reaches the client."""
        raw, hit = _scrub(raw, self._redaction_needles(extra))
        if hit:
            self.app.state.bump("redacted_responses")
        return raw

    def _redaction_needles(self, extra=()) -> list:
        needles = self.app.secret_needles() + [x.encode() for x in extra if x]
        return sorted({n for n in needles if len(n) >= REDACTION_MIN_LEN}, key=len, reverse=True)

    def _send_provider_error(self, status, raw: bytes, name, true_id, headers=None, secrets=()) -> int:
        raw = self._redact(raw, secrets)
        headers = dict(headers or {"x-arth-upstream": name, "x-arth-model": true_id})
        headers["x-arth-error-reason"] = f"upstream_http_{status}"
        try:
            obj = json.loads(raw)
        except ValueError:
            obj = None
        if is_anthropic_error_shape(obj):
            # Forwarded unmodified: Claude Code's capability-rejection recovery matches on the wording.
            return self._send(status, raw, headers)
        err_type = {401: "authentication_error", 403: "permission_error", 404: "not_found_error",
                    429: "rate_limit_error"}.get(status, "api_error" if status >= 500 else "invalid_request_error")
        return self._send(status, anthropic_error_body(
            err_type, f"upstream_http_{status}",
            f"{name} answered HTTP {status} with a non-Anthropic error body"), headers)

    # -- upstream I/O -----------------------------------------------------------

    def _send_upstream(self, conn, method, target, headers, body: bytes):
        try:
            conn.putrequest(method, target, skip_host=True, skip_accept_encoding=True)
            for k, v in headers:
                conn.putheader(k, v)
            if body or method in ("POST", "PUT"):
                conn.putheader("Content-Length", str(len(body)))
            conn.endheaders(body if body else None)
            if conn.sock is not None:
                conn.sock.settimeout(self.app.read_timeout)
            # Watch the client while waiting for the first response byte too: a
            # client that leaves here would otherwise go unnoticed and the
            # upstream would generate a whole answer for nobody.
            waiting = DisconnectWatcher(self.connection, conn)
            waiting.start()
            try:
                return conn.getresponse()
            except (OSError, http.client.HTTPException, ValueError, AttributeError):
                if waiting.fired:   # the client went away, not the upstream
                    raise ClientGone("client disconnected while waiting for the upstream")
                raise
            finally:
                waiting.halt()
                waiting.join(1.0)
        except ClientGone:
            conn.close()
            raise
        except (socket.timeout, TimeoutError) as exc:
            conn.close()
            raise UpstreamTransient("upstream_timeout", f"timed out ({type(exc).__name__})")
        except (OSError, http.client.HTTPException) as exc:
            conn.close()
            raise UpstreamTransient("upstream_unreachable", type(exc).__name__)

    def _start_stream_response(self, resp, extra_headers: dict, passthrough_headers: bool):
        self.send_response(resp.status)
        if passthrough_headers:
            for k, v in resp.getheaders():
                if k.lower() not in HOP_BY_HOP:
                    self.send_header(k, v)
        else:
            self.send_header("Content-Type", resp.getheader("Content-Type") or "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
        for k, v in extra_headers.items():
            self.send_header(k, v)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

    def _write_chunk(self, data: bytes) -> int:
        if data:
            self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
        return len(data)

    def _relay_raw(self, conn, resp, extra_headers: dict, observer=None) -> int:
        """Anthropic pass-through: bytes relayed as they arrive, encoded or not."""
        sent = 0
        if self.command == "HEAD" or resp.status in (204, 304):
            self.send_response(resp.status)
            for k, v in resp.getheaders():
                if k.lower() not in HOP_BY_HOP:
                    self.send_header(k, v)
            for k, v in extra_headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", resp.getheader("Content-Length") or "0")
            self.end_headers()
            conn.close()
            return 0
        watcher = DisconnectWatcher(self.connection, conn)
        watcher.start()
        try:
            self._start_stream_response(resp, extra_headers, passthrough_headers=True)
            while True:
                chunk = resp.read1(65536)
                if not chunk:
                    break
                sent += self._write_chunk(chunk)
                if observer is not None:
                    observer.feed(chunk)
            self.wfile.write(b"0\r\n\r\n")
        except (OSError, http.client.HTTPException):
            self.close_connection = True
        except (ValueError, AttributeError):
            # DisconnectWatcher._abort() closes the connection under a blocked
            # read; http.client then raises these. Only that race is expected.
            self.close_connection = True
            if not watcher.fired:
                raise
        finally:
            watcher.stop.set()
            conn.close()
            if observer is not None:
                observer.finish()
                self.app.state.record_usage(None, observer.fallback_model, observer.tap, observer.dead)
            if watcher.fired:   # the upstream was shut down because the client went away
                self.close_connection = True
                self.app.state.bump("client_disconnects")
        return sent

    def _relay_sse(self, conn, resp, extra_headers: dict, true_id: str, tap=None, secrets=()) -> int:
        """Provider SSE: relayed event by event, unbuffered (pings included).
        Only `message_start` is touched — its model becomes the true id. While
        the upstream is silent the proxy adds `event: ping` frames, at event
        boundaries only, so Claude Code's stream idle timer never fires on a
        slow local prompt read (see SSE_PING_INTERVAL_S)."""
        sent = 0
        lock = threading.Lock()
        state = {"at_boundary": True, "last_write": time.monotonic(), "dead": False}
        done = threading.Event()
        needles, redacted = self._redaction_needles(secrets), False

        def write(data: bytes) -> int:
            with lock:
                n = self._write_chunk(data)
                state["last_write"] = time.monotonic()
                return n

        def keepalive():
            while not done.wait(min(1.0, self.app.sse_ping_interval / 4)):
                with lock:
                    if (not done.is_set() and state["at_boundary"] and not state["dead"]
                            and time.monotonic() - state["last_write"] >= self.app.sse_ping_interval):
                        try:
                            self._write_chunk(SSE_PING_FRAME)
                            self.wfile.flush()
                            state["last_write"] = time.monotonic()
                            self.app.state.bump("sse_keepalive_pings")
                        except OSError:
                            state["dead"] = True   # client gone; the watcher tears the upstream down
                            return

        watcher = DisconnectWatcher(self.connection, conn)
        watcher.start()
        pinger = threading.Thread(target=keepalive, daemon=True)
        clean_end = False       # upstream sent message_stop
        upstream_error = False  # upstream sent its own error event (terminal)
        try:
            with lock:
                self._start_stream_response(resp, extra_headers, passthrough_headers=False)
                state["last_write"] = time.monotonic()
            pinger.start()
            event: list[bytes] = []
            while True:
                line = resp.readline()
                if not line:
                    break
                if line.startswith(b"data:") and b"message_start" in line:
                    line = _label_sse_data(line, true_id, tap)
                elif tap is not None and line.startswith(b"data:") and b"message_delta" in line:
                    tap.feed_line(line)
                line, line_hit = _scrub(line, needles)      # every frame, error frames included
                redacted = redacted or line_hit
                if line.startswith(b"event:") and line[6:].strip() == b"error":
                    upstream_error = True      # terminal even when its data is not Anthropic JSON
                if line.startswith(b"data:") and (b"message_stop" in line or b"error" in line):
                    try:
                        kind = (json.loads(line[5:].strip()) or {}).get("type")
                    except (ValueError, AttributeError):
                        kind = None
                    if kind == "message_stop":
                        clean_end = True
                    elif kind == "error":
                        upstream_error = True
                event.append(line)
                with lock:
                    state["at_boundary"] = False
                if line in (b"\n", b"\r\n"):
                    sent += write(b"".join(event))
                    event = []
                    with lock:
                        state["at_boundary"] = True
                        if clean_end or upstream_error:
                            state["dead"] = True   # the stream is over: no keepalive after its last event
            if event:
                if clean_end or upstream_error:
                    tail = b"".join(event)
                    sent += write(tail if tail.endswith((b"\n\n", b"\r\n\r\n")) else tail + b"\n")
                else:
                    # An event cut off by upstream EOF: never merge it with the
                    # error frame below (that would be one invalid SSE event).
                    self.app.state.bump("sse_partial_event_dropped")
            if not clean_end and not upstream_error and not watcher.fired:
                # The upstream ended the stream without message_stop: say so in
                # the stream instead of a clean-looking EOF.
                sent += write(b'event: error\ndata: {"type":"error","error":{"type":"api_error",'
                              b'"message":"arth-proxy: upstream stream ended before message_stop"}}\n\n')
                self.app.state.bump("sse_upstream_truncated")
            with lock:
                state["dead"] = True     # no ping may follow the terminator
                self.wfile.write(b"0\r\n\r\n")
        except (OSError, http.client.HTTPException):
            self.close_connection = True
        except (ValueError, AttributeError):
            # DisconnectWatcher._abort() closes the connection under a blocked
            # readline(); http.client then raises these (reproduced 2026-11-29:
            # AttributeError 'NoneType' object has no attribute 'close' in
            # _close_conn). Only that race is expected — anything else stays loud.
            self.close_connection = True
            if not watcher.fired:
                raise
        finally:
            with lock:
                state["dead"] = True
            done.set()
            watcher.stop.set()
            conn.close()
            if redacted:
                self.app.state.bump("redacted_responses")
            if watcher.fired:   # the upstream was shut down because the client went away
                self.close_connection = True
                self.app.state.bump("client_disconnects")
        return sent


def _fallback_model(fb: dict, primary_row: dict) -> dict:
    models = fb.get("models") or [{}]
    for m in models:
        if m.get("id") == primary_row.get("id"):
            return m
    for m in models:
        if m.get("tier_hint") == primary_row.get("tier_hint"):
            return m
    return models[0]


def _scrub(raw: bytes, needles) -> tuple:
    hit = False
    for n in needles:
        if n in raw:
            raw, hit = raw.replace(n, b"[redacted]"), True
    return raw, hit


def _accepts_gzip(header) -> bool:
    for part in (header or "").split(","):
        coding, _, params = part.strip().partition(";")
        if coding.strip().lower() in ("gzip", "x-gzip", "*"):
            q = params.replace(" ", "").lower()
            return not (q.startswith("q=0") and q.strip("q=0.") == "")
    return False


def _label_json(raw: bytes, true_id: str, tap=None) -> bytes:
    try:
        obj = json.loads(raw)
    except ValueError:
        return raw
    if tap is not None:
        tap.feed_json(obj)      # side channel: the upstream's own model + usage, before relabelling
    if isinstance(obj, dict) and "model" in obj and obj["model"] != true_id:
        obj["model"] = true_id
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
    return raw


def _label_sse_data(line: bytes, true_id: str, tap=None) -> bytes:
    try:
        obj = json.loads(line[5:].strip())
    except ValueError:
        return line
    if tap is not None:
        tap.feed_event(obj)     # side channel: the upstream's own model + usage, before relabelling
    msg = obj.get("message") if isinstance(obj, dict) else None
    if obj.get("type") == "message_start" and isinstance(msg, dict) and msg.get("model") != true_id:
        msg["model"] = true_id
        eol = b"\r\n" if line.endswith(b"\r\n") else b"\n"
        return b"data: " + json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode() + eol
    return line


# ---------------------------------------------------------------------------
# App + server
# ---------------------------------------------------------------------------

class App:
    def __init__(self, config_path: Path, home: Path, anthropic_upstream: str, subagents_only: bool,
                 read_timeout: float, sse_ping_interval: float = SSE_PING_INTERVAL_S,
                 canary: "CanaryMatcher | None" = None, anthropic_credential: str | None = None,
                 oauth_beta: str = ANTHROPIC_OAUTH_BETA, launcher: str | None = None,
                 provider_keys: dict | None = None, allowed_anthropic=ANTHROPIC_ALLOWED_PATHS):
        self.provider_keys = dict(provider_keys or {})      # in-memory only (--secrets-fd)
        self.allowed_anthropic = set(allowed_anthropic)
        self.canary = canary
        self.anthropic_credential = anthropic_credential   # never logged, never in /health
        self.oauth_beta = oauth_beta
        self.launcher = launcher
        self.config = Config(config_path)
        self.home = home
        self.anthropic_upstream = anthropic_upstream.rstrip("/")
        self.subagents_only = subagents_only
        self.read_timeout = read_timeout
        self.sse_ping_interval = sse_ping_interval
        self.state = State()
        self.config.refresh()

    def secret_needles(self) -> list:
        needles = list(self.canary.needles) if self.canary is not None else []
        if self.anthropic_credential:
            needles.append(self.anthropic_credential.encode())
        needles += [v.encode() for v in self.provider_keys.values() if v]
        return needles

    def health_line(self, provider: str) -> str:
        """`ok` | `warn <text>` | `fail <text>` for the ACTIVE lane's provider.
        Local reads only (config, key presence by name, the newest conformance
        record) — never a network call, so it always answers inside the
        briefing's one-second budget."""
        self.config.refresh()
        if not PROVIDER_NAME_RE.match(provider or ""):
            return "fail no provider named — expected /health/line?provider=<name>"
        p = self.config.providers.get(provider)
        if p is None:
            return (f"fail {provider} is not admitted in {self.config.path.name} — run: "
                    f"scripts/provider-registry.sh probe {provider} && scripts/provider-registry.sh generate")
        auth_env = p.get("auth_env")
        if auth_env and not resolve_credential(auth_env, self.home, self.provider_keys):
            return f"fail key {auth_env} is missing — run: scripts/arth-keys.sh set {auth_env}"
        rec = latest_conformance(self.home, provider)
        reprobe = f"re-probe: scripts/provider-registry.sh probe {provider} && scripts/provider-registry.sh generate"
        if rec is None:
            return f"warn no conformance record for {provider} — {reprobe}"
        date, admissible, has_rtv_key, rec_rtv = rec
        if not admissible:
            return f"warn the latest conformance run for {provider} failed ({date}) — {reprobe}"
        if p.get("hosting") == "local":
            # Local evidence is keyed by runtime version (provider_registry
            # _admission; cand-inkling2 FAILed on LM Studio 0.4.18, passed on
            # 0.4.29). A config generated before that keying, or a newer
            # record on another version, means this lane is routing on
            # evidence admission would no longer count. Local reads only.
            admitted_rtv = p.get("runtime_version")
            if not has_rtv_key:
                return (f"warn the latest conformance record for {provider} ({date}) has no runtime "
                        f"version — it predates runtime-version keying — {reprobe}")
            if not rec_rtv:
                return (f"warn the probe for the latest conformance record for {provider} ({date}) could "
                        f"not read the runtime version — {reprobe}")
            if rec_rtv != admitted_rtv:
                return (f"warn the latest conformance record for {provider} is on runtime {rec_rtv}, "
                        f"but this lane was admitted on {admitted_rtv or 'no recorded version'} — {reprobe}")
            # The installed LM Studio may have moved on since generate (an
            # upgrade nobody re-probed). Re-derive the current key from LM
            # Studio's own state files — local reads + libproc/proc, no network.
            if p.get("runtime") == "lmstudio" and p.get("model_format"):
                # The SAME port admission used (written by generate), so the
                # key re-derived here is the key generate computed.
                port = p.get("runtime_port")
                current, why = lmstudio_state.lmstudio_version(port, p.get("model_format"))
                if current != admitted_rtv:
                    now = current or f"an undetectable version ({why})"
                    return (f"warn LM Studio is now {now}, but this lane was admitted on {admitted_rtv} — "
                            f"{reprobe}")
        try:
            age = (time.time() - time.mktime(time.strptime(date, "%Y-%m-%d"))) / 86400
        except ValueError:
            age = 0
        if age > CONFORMANCE_FRESH_DAYS:
            return f"warn conformance record for {provider} is {int(age)} days old — {reprobe}"
        with self.state.lock:
            last = dict(self.state.upstreams.get(provider) or {})
        if last.get("last_error"):
            return f"warn the last request to {provider} failed ({last['last_error']}, {last.get('last_at')})"
        return "ok"

    def health(self) -> dict:
        self.config.refresh()
        cfg, st = self.config, self.state
        providers = []
        for name in sorted(cfg.providers):
            p = cfg.providers[name]
            auth_env = p.get("auth_env")
            providers.append({
                "name": name, "hosting": p.get("hosting"),
                "models": [m.get("id") for m in p.get("models", [])],
                "outage_fallback": p.get("outage_fallback"),
                "credential": ("n/a" if not auth_env else
                               ("present" if resolve_credential(auth_env, self.home, self.provider_keys) else "missing")),
                "auth_env": auth_env,
                "conformance": p.get("conformance"),
                "strip_fields": (p.get("anthropic_wire") or {}).get("strip_fields") or [],
                "learned_strip_fields": sorted(st.learned_strips.get(name, ())),
                "in_outage_cooldown": st.is_down(name),
            })
        with st.lock:
            counters, upstreams = dict(st.counters), dict(st.upstreams)
            active = st.active
            upstream_models = dict(st.upstream_models)
            tokens_by_model = {k: dict(v) for k, v in st.tokens_by_model.items()}
        counters.setdefault("guard_main_loop_repoint", 0)
        for k in ("outbound_blocked", "unparsed_responses", "redacted_responses", "refused_paths"):
            counters.setdefault(k, 0)
        return {
            "service": "arth-proxy", "version": VERSION, "pid": os.getpid(),
            "started_at": _iso(st.started_at),
            "config": {"path": str(cfg.path), "mtime": cfg.mtime_iso(), "generated_at": cfg.generated_at,
                       "error": cfg.error},
            "anthropic_upstream": self.anthropic_upstream,
            "claude_pin": cfg.claude_pin,
            "guard": {"subagents_only": self.subagents_only},
            "admitted_providers": providers,
            "upstreams": upstreams,
            "counters": counters,
            "boot_id": st.boot_id,
            "active_requests": active,
            "upstream_models": upstream_models,
            "tokens_by_model": tokens_by_model,
            "canary_armed": self.canary is not None,
            "canary_count": self.canary.count if self.canary is not None else 0,
            "read_timeout_s": self.read_timeout,
            "credential_injection": "armed" if self.anthropic_credential else "off",
            "launcher": self.launcher,
        }


CONFORMANCE_FRESH_DAYS = 14   # keep in step with scripts/lib/provider_registry.py


def latest_conformance(home: Path, provider: str):
    """(date, admissible, has_runtime_version_key, runtime_version) of the newest
    ~/.arthai/conformance/<provider>-YYYY-MM-DD.json, or None."""
    conf_dir = home / ".arthai" / "conformance"
    pattern = re.compile(r"^" + re.escape(provider) + r"-(\d{4}-\d{2}-\d{2})\.json$")
    best = None
    try:
        for f in conf_dir.iterdir():
            m = pattern.match(f.name)
            if m and (best is None or m.group(1) > best[0]):
                best = (m.group(1), f)
    except OSError:
        return None
    if best is None:
        return None
    record = lmstudio_state.read_json(best[1])
    if not isinstance(record, dict):
        return best[0], False, False, None
    summary = record.get("summary")
    admissible = isinstance(summary, dict) and summary.get("admissible_for_execution") is True
    rtv = record.get("runtime_version")
    return best[0], admissible, "runtime_version" in record, (rtv if isinstance(rtv, str) else None)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128
    allow_reuse_address = True


def make_server(host: str, port: int, app: App) -> Server:
    if host not in LOOPBACK_HOSTS:
        raise SystemExit(f"arth-proxy: refusing to bind {host!r} — loopback only (127.0.0.1)")
    if host == "localhost":
        host = "127.0.0.1"
    if host == "::1":
        Server.address_family = socket.AF_INET6
    srv = Server((host, port), Handler)
    srv.app = app   # type: ignore[attr-defined]
    return srv


def _read_secrets_fd(fd: int) -> dict:
    """Read the secrets handed over on an inherited fd (line-framed, closed after
    one read) so they never enter this process's environment or argv:
      anthropic_credential=<value> | canary=<value> (repeatable) | provider_key.<ENV_NAME>=<value>"""
    chunks = []
    try:
        while True:
            part = os.read(fd, 65536)
            if not part:
                break
            chunks.append(part)
    finally:
        os.close(fd)
    out = {"anthropic_credential": None, "canary": [], "provider_keys": {}}
    for line in b"".join(chunks).decode().splitlines():
        if not line.strip():
            continue
        key, sep, value = line.partition("=")
        if not sep or not value:
            raise ValueError("malformed secrets line")
        if key == "anthropic_credential":
            out["anthropic_credential"] = value.strip()
        elif key == "canary":
            out["canary"].append(value)
        elif key.startswith("provider_key.") and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key[13:]):
            out["provider_keys"][key[13:]] = value
        else:
            raise ValueError("unknown secrets key")
    return out


def _take_env(name: str):
    """Read an env var ONCE and remove it from this process's environment."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name or ""):
        return None
    return os.environ.pop(name, None)


def cmd_serve(args) -> int:
    home = Path(os.environ.get("HOME", str(Path.home())))
    config_path = Path(args.config) if args.config else home / ".arthai" / "proxy" / "config.json"
    handler: logging.Handler
    if args.log:
        Path(args.log).parent.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(args.log, maxBytes=5 * 1024 * 1024, backupCount=3)
    else:
        handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%dT%H:%M:%S%z"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)

    upstream = args.anthropic_upstream or os.environ.get("ARTH_PROXY_ANTHROPIC_UPSTREAM") or ANTHROPIC_UPSTREAM
    canary_values: list[str] = []
    credential = None
    provider_keys: dict[str, str] = {}
    if args.secrets_fd is not None:
        try:
            blob = _read_secrets_fd(args.secrets_fd)
        except (OSError, ValueError) as exc:
            print(f"arth-proxy: cannot read --secrets-fd {args.secrets_fd}: {type(exc).__name__}", file=sys.stderr)
            return 2
        credential = blob["anthropic_credential"]
        canary_values += blob["canary"]
        provider_keys = blob["provider_keys"]
    if args.canary_env:
        canary_values += (_take_env(args.canary_env) or "").splitlines()
    if args.anthropic_credential_env:
        env_cred = (_take_env(args.anthropic_credential_env) or "").strip()
        if not env_cred or credential:
            print("arth-proxy: --anthropic-credential-env is unset or empty, or a credential also arrived on --secrets-fd",
                  file=sys.stderr)
            return 2
        credential = env_cred
    canary = None
    canary_values = list(dict.fromkeys(v.strip() for v in canary_values if len(v.strip()) >= CANARY_MIN_LEN))
    if args.canary_env or (args.secrets_fd is not None and canary_values):
        if not canary_values:
            print(f"arth-proxy: the canary set holds no value of >= {CANARY_MIN_LEN} chars; "
                  "refusing to start with the tripwire unarmed", file=sys.stderr)
            return 2
        canary = CanaryMatcher(canary_values)
    if credential and upstream.rstrip("/") != ANTHROPIC_UPSTREAM and not args.unsafe_test_upstream:
        print("arth-proxy: a held Anthropic credential is only ever sent to https://api.anthropic.com "
              "(--unsafe-test-upstream is for tests)", file=sys.stderr)
        return 2
    allowed = list(ANTHROPIC_ALLOWED_PATHS)
    for spec in args.allow_anthropic_path or []:
        m = re.fullmatch(r"([A-Z]+) (/\S*)", spec)
        if not m:
            print("arth-proxy: --allow-anthropic-path expects 'METHOD /path'", file=sys.stderr)
            return 2
        allowed.append((m.group(1), m.group(2)))
    launcher = log_id(os.environ.get("ARTH_PROXY_LAUNCHER"))
    app = App(config_path, home, anthropic_upstream=upstream,
              subagents_only=not args.allow_main_loop, read_timeout=args.read_timeout,
              sse_ping_interval=args.sse_ping_interval, canary=canary, anthropic_credential=credential,
              oauth_beta=args.anthropic_oauth_beta, launcher=None if launcher == "-" else launcher,
              provider_keys=provider_keys, allowed_anthropic=allowed)
    try:
        srv = make_server(args.host, args.port, app)
    except OSError as exc:
        print(f"arth-proxy: cannot bind {args.host}:{args.port} — {exc.strerror or exc}", file=sys.stderr)
        return 1
    log.info("start version=%s bind=%s:%d config=%s admitted=%s subagents_only=%s anthropic_upstream=%s",
             VERSION, args.host, srv.server_address[1], config_path,
             ",".join(sorted(app.config.providers)) or "none", app.subagents_only, app.anthropic_upstream)
    if canary is not None or credential:
        log.info("hooks canary_armed=%s credential_injection=%s", canary is not None, "armed" if credential else "off")
    if args.port_file:
        Path(args.port_file).write_text(str(srv.server_address[1]))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        log.info("stop")
    return 0


# ---------------------------------------------------------------------------
# verify — one real end-to-end request THROUGH the router, with a tool call
# ---------------------------------------------------------------------------

VERIFY_TOOL = {"name": "get_time", "description": "Get the current time in a named city.",
               "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}


def cmd_verify(args) -> int:
    """Exit 0 only when a tool_use round trip through the router succeeded on
    the named provider model AND the router labelled it truthfully. Prints one
    JSON object; `reason` is typed on failure."""
    base = f"http://127.0.0.1:{args.port}"
    result = {"ok": False, "model": args.model, "reason": None}

    def post(body):
        conn = http.client.HTTPConnection("127.0.0.1", args.port, timeout=args.timeout)
        conn.request("POST", "/v1/messages", body=json.dumps(body).encode(),
                     headers={"content-type": "application/json", "anthropic-version": "2023-06-01",
                              # The verification is a delegated call, not the main loop.
                              "x-claude-code-agent-id": "arth-proxy-verify"})
        resp = conn.getresponse()
        raw = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        try:
            return resp.status, json.loads(raw), hdrs
        except ValueError:
            return resp.status, None, hdrs

    try:
        turn1 = {"model": args.model, "max_tokens": 2048, "tools": [VERIFY_TOOL],
                 "messages": [{"role": "user", "content": "What time is it in Tokyo? Use the get_time tool."}]}
        started = time.monotonic()
        status, obj, hdrs = post(turn1)
        result["upstream"] = hdrs.get("x-arth-upstream")
        result["served_model"] = hdrs.get("x-arth-model")
        if status != 200 or not isinstance(obj, dict):
            result["reason"] = hdrs.get("x-arth-error-reason") or f"http_{status}"
            result["detail"] = ((obj or {}).get("error") or {}).get("message", "")[:300] if isinstance(obj, dict) else ""
            raise StopIteration
        tool_use = next((b for b in obj.get("content", []) if b.get("type") == "tool_use"
                         and b.get("name") == "get_time" and b.get("input")), None)
        if tool_use is None:
            result["reason"] = "no_tool_use_block"
            raise StopIteration
        bare = args.model.split("/", 1)[1] if "/" in args.model else args.model
        if obj.get("model") != hdrs.get("x-arth-model") or not str(obj.get("model")).endswith(bare.split("/")[-1]):
            result["reason"] = "label_truth_violated"
            raise StopIteration
        turn2 = dict(turn1, messages=turn1["messages"] + [
            {"role": "assistant", "content": obj["content"]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_use["id"], "content": "14:07 JST"}]}])
        status, obj2, hdrs2 = post(turn2)
        text = " ".join(b.get("text", "") for b in (obj2 or {}).get("content", []) if b.get("type") == "text") \
            if isinstance(obj2, dict) else ""
        if status != 200 or not text:
            result["reason"] = hdrs2.get("x-arth-error-reason") or "no_text_after_tool_result"
            raise StopIteration
        result.update(ok=True, duration_ms=int((time.monotonic() - started) * 1000),
                      tool_input=tool_use.get("input"), stripped=hdrs.get("x-arth-stripped"))
    except StopIteration:
        pass
    except (OSError, http.client.HTTPException) as exc:
        result["reason"] = f"router_unreachable:{type(exc).__name__}"
        result["detail"] = f"nothing answered on {base} — start it: scripts/arth-proxy.sh start"
    print(json.dumps(result))
    return 0 if result["ok"] else 1


# ---------------------------------------------------------------------------
# settings — point ONE project's Claude Code at the router, reversibly
# ---------------------------------------------------------------------------
#
# Read-merge-write on <project>/.claude/settings.local.json (per-user, never
# committed). Only the two `env` keys below are ever touched; what was there
# before is recorded in ~/.arthai/proxy/active.json so `remove` restores it
# exactly. A key the user changed after `apply` is left alone on `remove`.

SETTINGS_KEYS = ("ANTHROPIC_BASE_URL", "ANTHROPIC_DEFAULT_SONNET_MODEL")


def _settings_values(model: str, port: int) -> dict:
    return {"ANTHROPIC_BASE_URL": f"http://127.0.0.1:{port}", "ANTHROPIC_DEFAULT_SONNET_MODEL": model}


def _read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return None


def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2) + "\n")
    os.replace(tmp, path)


def cmd_settings(args) -> int:
    home = Path(os.environ.get("HOME", str(Path.home())))
    marker = home / ".arthai" / "proxy" / "active.json"
    if args.action == "show":
        print(json.dumps({"env": _settings_values(args.model, args.port)}, indent=2))
        return 0

    if args.action == "apply":
        project = Path(args.project).resolve()
        target = project / ".claude" / "settings.local.json"
        try:
            settings = _read_json(target)
        except ValueError:
            print(f"arth-proxy: {target} is not valid JSON — fix it first; nothing was changed", file=sys.stderr)
            return 1
        created_file = settings is None
        settings = settings if isinstance(settings, dict) else {}
        env = settings.get("env")
        created_env = not isinstance(env, dict)
        env = env if isinstance(env, dict) else {}
        wanted = _settings_values(args.model, args.port)
        current_url = env.get("ANTHROPIC_BASE_URL")
        if current_url and not re.match(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?/?$", current_url):
            print(f"arth-proxy: {target} already points ANTHROPIC_BASE_URL at {current_url} — that is not this "
                  "router, so it is left alone. Remove it yourself if you want the router instead.", file=sys.stderr)
            return 1
        previous = {k: env.get(k) for k in SETTINGS_KEYS}
        old_marker = _read_json(marker) if marker.exists() else None
        if isinstance(old_marker, dict) and old_marker.get("project") == str(project):
            previous = old_marker.get("previous", previous)      # re-apply: keep the ORIGINAL prior values
        env.update(wanted)
        settings["env"] = env
        _write_json(target, settings)
        _write_json(marker, {"project": str(project), "settings_file": str(target), "port": args.port,
                             "provider": args.model.split("/", 1)[0], "model": args.model,
                             "applied": wanted, "previous": previous,
                             "created_file": created_file, "created_env": created_env,
                             "script": args.script or "", "applied_at": _iso(time.time())})
        print(f"arth-proxy: wrote {', '.join(SETTINGS_KEYS)} to {target} — they load in NEW sessions")
        return 0

    # remove
    m = _read_json(marker) if marker.exists() else None
    if not isinstance(m, dict):
        print("arth-proxy: no applied settings on record — nothing to remove")
        return 0
    target = Path(m["settings_file"])
    try:
        settings = _read_json(target)
    except ValueError:
        print(f"arth-proxy: {target} is not valid JSON — remove {', '.join(SETTINGS_KEYS)} from its env block by hand",
              file=sys.stderr)
        return 1
    kept = []
    if isinstance(settings, dict) and isinstance(settings.get("env"), dict):
        env = settings["env"]
        for k in SETTINGS_KEYS:
            if k not in env:
                continue
            if env[k] != (m.get("applied") or {}).get(k):
                kept.append(k)                                   # the user changed it since — not ours any more
                continue
            prior = (m.get("previous") or {}).get(k)
            if prior is None:
                del env[k]
            else:
                env[k] = prior
        if not env and m.get("created_env"):
            del settings["env"]
        if not settings and m.get("created_file"):
            target.unlink()
        else:
            _write_json(target, settings)
    marker.unlink()
    print(f"arth-proxy: removed the router settings from {target}"
          + (f" (left alone, changed since apply: {', '.join(kept)})" if kept else "")
          + " — new sessions talk to Anthropic directly")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="arth_proxy.py", description="local model router (W2)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=DEFAULT_PORT)
    s.add_argument("--config", default=None)
    s.add_argument("--log", default=None)
    s.add_argument("--port-file", default=None, help="write the bound port here (tests use --port 0)")
    s.add_argument("--anthropic-upstream", default=None, help=argparse.SUPPRESS)
    s.add_argument("--allow-main-loop", action="store_true",
                   help="let requests without x-claude-code-agent-id reach a provider (eval arms)")
    s.add_argument("--read-timeout", type=float, default=READ_TIMEOUT_S)
    # TEST ONLY: the env var stays in the process's initial environment (`ps eww`, /proc/<pid>/environ).
    # The launcher (tests/eval/phase4/start-proxy.sh) must use --secrets-fd; a suite-86 lint asserts it never names these.
    s.add_argument("--canary-env", default=None, metavar="NAME",
                   help="TEST ONLY (use --secrets-fd): env var holding newline-separated credentials that must never "
                        "leave on the provider path; read once and removed from os.environ, but still visible in the "
                        "process's initial environment")
    s.add_argument("--anthropic-credential-env", default=None, metavar="NAME",
                   help="TEST ONLY (use --secrets-fd): env var holding the Anthropic OAuth token the proxy injects "
                        "on the Claude passthrough; read once and removed from os.environ, but still visible in the "
                        "process's initial environment")
    s.add_argument("--secrets-fd", type=int, default=None, metavar="N",
                   help="read the credential, canary values and provider keys once from this inherited fd "
                        "(line-framed); they never enter the environment or argv")
    s.add_argument("--allow-anthropic-path", action="append", metavar="'METHOD /path'",
                   help="extra method+path the held Anthropic credential may be used on")
    s.add_argument("--unsafe-test-upstream", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--anthropic-oauth-beta", default=ANTHROPIC_OAUTH_BETA,
                   help="anthropic-beta flag added with an injected credential (the default was verified live, P0.8)")
    s.add_argument("--sse-ping-interval", type=float, default=SSE_PING_INTERVAL_S,
                   help="seconds of upstream silence before an SSE keepalive ping")
    v = sub.add_parser("verify")
    v.add_argument("model", help="<provider>/<model id>")
    v.add_argument("--port", type=int, default=DEFAULT_PORT)
    v.add_argument("--timeout", type=float, default=120.0)
    st = sub.add_parser("settings")
    st.add_argument("action", choices=["show", "apply", "remove"])
    st.add_argument("--model", default="", help="<provider>/<model id> for the sonnet alias")
    st.add_argument("--project", default=".", help="project dir whose .claude/settings.local.json is edited")
    st.add_argument("--port", type=int, default=DEFAULT_PORT)
    st.add_argument("--script", default="", help=argparse.SUPPRESS)
    sub.add_parser("version")
    return p


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "serve":
        return cmd_serve(args)
    if args.cmd == "verify":
        return cmd_verify(args)
    if args.cmd == "settings":
        if args.action != "remove" and "/" not in args.model:
            print("arth-proxy: settings show|apply needs --model <provider>/<model id>", file=sys.stderr)
            return 2
        return cmd_settings(args)
    print(VERSION)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
