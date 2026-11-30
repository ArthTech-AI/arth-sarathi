#!/usr/bin/env python3
"""Migrate an installed ~/.arthai compose file to loopback-only port bindings.

Installs written before the local-only change publish the stack on every
interface ("4319:4319"), so the engine, dashboard and (with the cloud override)
the Docker socket are reachable from the LAN with no auth. This rewrites ONLY
the offending port tokens to 127.0.0.1 and leaves every other byte intact.

Python port of arth-intelligence packages/shared/src/local-only.ts and
packages/cli/src/commands/compose-loopback.ts (PR #268), with the same rules:
  - loopback hosts are exactly 127.0.0.1, localhost, ::1 ([::1]), and
    ${VAR:-<loopback>} (the default is loopback). ${VAR-...} in a port is refused:
    a set-but-empty VAR expands to "", i.e. every interface
  - short syntax [IP:][HOST:]CONTAINER[/PROTO] -> "127.0.0.1:HOST:CONTAINER/PROTO"
    (container-only "9000" -> "127.0.0.1::9000", quote style kept)
  - long syntax: host_ip is set to 127.0.0.1, or inserted after the `- target:` line
  - block lists, flow lists (incl. multi-line), anchors/aliases are followed
  - a file that is already loopback-only is not touched (no backup)
  - line endings (LF or CRLF, per line) are preserved

Docker has the last word. Every decision is made on Docker's resolved model of the
exact file set (`docker compose --profile '*' --project-directory <dir> -f ... config`),
the same rules as arth-intelligence#268 (owner decision 2026-11-29, NO LAN opt-in):
  R1 nothing is published beyond loopback (127.0.0.1, ::1, localhost), any port
     form, any service, any profile: rewritten to 127.0.0.1, or refused
  R2 networking is an allow-list: network_mode "", none, bridge, default, service:X
     (inherits X) or container:<service of this file>; any other value is a network
     name that must inspect as bridge/overlay. Every attached network is inspected
     by its real name: existing => bridge/overlay; external => must exist; new
     project network => driver bridge, overlay or none. Network options (declared
     driver_opts and an existing network's Options) are an allow-list too:
     driver.mtu, bridge.enable_icc, bridge.enable_ip_masquerade (and
     overlay.vxlanid_list on overlay only); gateway_mode_ipv4/6 only "nat";
     host_binding_ipv4 only loopback; anything else (bridge.name, routed,
     nat-unprotected, trusted_host_interfaces, encrypted, ...) is refused. A
     project network must pass on BOTH its real state and its declaration;
     an external one on its real state. Per-endpoint driver_opts are refused.
  R3 the old AUTH_ENABLED + ARTH_ADMIN_TOKEN opt-in is gone; such installs are
     migrated with "LAN access is not supported at launch; use an SSH tunnel ..."
  R4 defence in depth: an exposed service that can control the host is refused:
     a `*.sock` target; a bind, driver_opts.device, or secrets:/configs: file that is
     `*.sock`, `/`, or a daemon socket (docker, rootless /run/user/<uid>, podman,
     containerd, Docker Desktop's docker.raw.sock) or any directory above one;
     volumes_from a host-capable service/container (fixpoint; external counts);
     privileged, pid/ipc: host, cap_add SYS_ADMIN/ALL, devices; DOCKER_HOST tcp/ssh.
  verify also refuses while a running arthai-* / claude-agents-* container is still
  published beyond loopback (an old container survives a file migration).
  A symlinked compose file pointing outside its directory is refused (rc 3).

A file the line scanner can't classify (JSON / flow mappings, YAML tags, a lone
`-`, `?` or quoted keys, ${VAR-...} or ${VAR:-host:port} in a port, a scalar
`ports:`, network_mode: host, non-UTF-8) is never rewritten; Docker's parse of the set decides whether it is
accepted (a NOTE is printed) or refused (owner decision 2026-11-29).

Writes are all-or-nothing: migrated text goes to `<name>.lo-tmp-<pid>-*` beside
the real file, the whole set must load in Docker with nothing disallowed, then
each file is backed up to <file>.bak-YYYYMMDD-HHMMSS (O_EXCL, -1, -2 ... if taken)
and the temp renamed over it; a failed rename restores the files already
replaced. A symlink inside the directory is migrated at its target (link kept).
Orphaned temps (both `<name>.lo-tmp-<pid>-*` and the older `.<name>.lo-tmp-*`,
owning PID gone) are swept first.

Usage:
  compose-loopback.py migrate FILE...   rewrite + back up + print the diff
     0 = nothing to change, 10 = migrated (recreate the stack),
     3 = refused: Docker's parse still breaks R1/R2/R4, or a symlink leaves
         the directory (printed), 4 = Docker can't load or
         validate the files (or isn't installed). Nothing is written on 3/4.
  compose-loopback.py verify  FILE...   the start gate: 0 = safe to `compose up`
     exactly these files, 3 = refused, 4 = can't load. (`check` = `verify`.)
  compose-loopback.py up      FILE...   verify, then `docker compose -f ... up -d`
     on the same list (--project-directory = first file's dir) only if verify
     returned 0; 5 = compose up itself failed, 3 = containers still LAN-bound after up.
  Files are given in compose order (base first, then overrides), as `-f A -f B`.
  migrate skips missing files; verify requires every file it is given.
Stdlib only.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

PORTISH = re.compile(r"^(\d+(-\d+)?|\$\{[^}]+\}|\$\w+)$")


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
# Only `:-`: with `${X-d}`, an X that is set but EMPTY expands to "" => empty
# host IP => every interface. `${X-d}` in a port is refused (unclassifiable).
VAR_DEFAULT = re.compile(r"^\$\{\w+:-(.*)\}$")
VAR_DASH_ONLY = re.compile(r"\$\{\w+-")


def is_loopback_host(host: str) -> bool:
    h = re.sub(r"^[\"']|[\"']$", "", host.strip())
    h = re.sub(r"^\[|\]$", "", h)
    m = VAR_DEFAULT.match(h)
    if m:  # ${X:-127.0.0.1}: loopback unless the user sets X themselves
        return is_loopback_host(m.group(1))
    return h in LOOPBACK_HOSTS


def var_default_has_colon(raw: str) -> bool:
    """${VAR:-3100:3000} style: an interpolation whose value holds a ':' can expand
    to any IP:HOST:CONTAINER mapping, so it can't be classified statically."""
    for body in re.findall(r"\$\{([^}]*)\}", raw):
        m = re.match(r"^\w+(?::?[-?+=])?(.*)$", body, re.S)
        rest = m.group(1) if m else body
        if ":" in rest:
            return True
    return False


def split_colons(s: str) -> list[str]:
    out, cur, depth = [], "", 0
    for i, c in enumerate(s):
        if (c == "$" and s[i + 1:i + 2] == "{") or c == "[":
            depth += 1
        if c in "}]" and depth > 0:
            depth -= 1
        if c == ":" and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += c
    out.append(cur)
    return out


def parse_short(raw: str):
    v = re.sub(r"^[\"']|[\"']$", "", raw.strip())
    if not v:
        return None
    proto = ""
    m = re.search(r"/(tcp|udp|sctp)$", v)
    if m:
        proto = m.group(0)
        v = v[: -len(proto)]
    if v.startswith("::1:"):  # bare IPv6 loopback, as Docker reads "::1:4321:4321"
        parts = ["[::1]"] + split_colons(v[4:])
        if len(parts) != 3:
            return None
    else:
        parts = split_colons(v)
    if len(parts) == 1:
        return {"container": parts[0], "proto": proto} if PORTISH.match(parts[0]) else None
    if len(parts) == 2:
        if not (PORTISH.match(parts[0]) and PORTISH.match(parts[1])):
            return None
        return {"host": parts[0], "container": parts[1], "proto": proto}
    if len(parts) == 3:
        if not PORTISH.match(parts[2]) or (parts[1] != "" and not PORTISH.match(parts[1])):
            return None
        return {"ip": re.sub(r"^\[|\]$", "", parts[0]), "host": parts[1],
                "container": parts[2], "proto": proto}
    return None


def is_loopback_mapping(raw: str) -> bool:
    m = parse_short(raw)
    return bool(m) and "ip" in m and is_loopback_host(m["ip"])


def strip_comment(line: str) -> str:
    q = None
    for i, c in enumerate(line):
        if q:
            if c == q:
                q = None
        elif c in "\"'":
            q = c
        elif c == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i]
    return line


def indent_of(line: str) -> int:
    m = re.search(r"\S", line)
    return m.start() if m else -1


def flow_tokens(lines, start_line, start_col):
    tokens, cur, cur_line, depth, q = [], "", start_line, 0, None
    for li in range(start_line, len(lines)):
        line = strip_comment(lines[li])
        ci = start_col if li == start_line else 0
        while ci < len(line):
            c = line[ci]
            ci += 1
            if q:
                cur += c
                if c == q:
                    q = None
                continue
            if c in "\"'":
                if not cur.strip():
                    cur_line = li
                q = c
                cur += c
                continue
            if c in "[{":
                depth += 1
                if depth == 1 and c == "[":
                    continue
            if c in "]}":
                depth -= 1
                if depth == 0:
                    if cur.strip():
                        tokens.append((cur.strip(), cur_line))
                    return tokens
            if c == "," and depth == 1:
                if cur.strip():
                    tokens.append((cur.strip(), cur_line))
                cur = ""
                continue
            if not cur.strip() and not c.isspace():
                cur_line = li
            cur += c
        cur += " "
    if cur.strip():
        tokens.append((cur.strip(), cur_line))
    return tokens


def long_entry_loopback(text: str) -> bool:
    m = re.search(r"host_ip\s*:\s*([^,}\s]+)", text)
    return bool(m) and is_loopback_host(m.group(1))


def scan(text: str) -> list[dict]:
    """Every port publication: dicts with line (1-based), kind, raw, loopback,
    and for long syntax host_ip_line / key_indent."""
    lines = text.split("\n")
    entries, seen = [], set()

    def push(e):
        k = (e["line"], e["raw"])
        if k not in seen:
            seen.add(k)
            entries.append(e)

    def find_anchor(name):
        rx = re.compile("&" + re.escape(name) + r"(\s|$)")
        for i, l in enumerate(lines):
            if rx.search(strip_comment(l)):
                return i
        return -1

    def short_entry(token, line):
        raw = re.sub(r"^&[\w.-]+\s+", "", token)
        if re.match(r"^\*[\w.-]+$", raw):
            a = find_anchor(raw[1:])
            sc = re.search("&" + re.escape(raw[1:]) + r"\s+(\S.*?)\s*$", strip_comment(lines[a])) if a >= 0 else None
            if sc:
                short_entry(sc.group(1), a)
            else:
                push({"line": line + 1, "kind": "short", "raw": raw, "loopback": False})
            return
        if raw.startswith("{"):
            push({"line": line + 1, "kind": "long", "raw": raw, "loopback": long_entry_loopback(raw)})
            return
        if VAR_DASH_ONLY.search(raw):
            push({"line": line + 1, "kind": "unclassifiable", "raw": raw, "loopback": False,
                  "reason": "${VAR-default} expands to '' when VAR is set but empty; use ${VAR:-default}"})
            return
        if var_default_has_colon(raw):
            push({"line": line + 1, "kind": "unclassifiable", "raw": raw, "loopback": False,
                  "reason": "${VAR:-...} holding a ':' can expand to any host mapping"})
            return
        ps = parse_short(raw) or {}
        push({"line": line + 1, "kind": "short", "raw": raw, "loopback": is_loopback_mapping(raw),
              "container": ps.get("container"), "proto": ps.get("proto", "").lstrip("/")})

    def scan_flow(li, col):
        for text_, line in flow_tokens(lines, li, col):
            short_entry(text_, line)

    def scan_block(li, key_indent):
        item_indent = -1
        for j in range(li + 1, len(lines)):
            line = strip_comment(lines[j])
            if not line.strip():
                continue
            ind = indent_of(line)
            is_item = re.match(r"^\s*-(\s|$)", line) is not None
            if ind < key_indent or (ind == key_indent and not is_item):
                return
            if not is_item:
                continue
            if item_indent == -1:
                item_indent = ind
            if ind != item_indent:
                continue
            value = re.sub(r"^\s*-\s*", "", line).strip()
            if re.match(r"^(target|published|host_ip|protocol|mode|name|app_protocol)\s*:", value):
                key_col = line.index(value)
                host_ip_line, loopback = None, False
                item = [(value, j)]
                for k in range(j + 1, len(lines)):
                    l2 = strip_comment(lines[k])
                    if not l2.strip():
                        continue
                    if indent_of(l2) <= ind:
                        break
                    item.append((l2.strip(), k))
                target, proto = None, ""
                for t, idx in item:
                    m = re.match(r"^host_ip\s*:\s*(\S+)\s*$", t)
                    if m:
                        host_ip_line = idx + 1
                        loopback = is_loopback_host(m.group(1))
                    m = re.match(r"^target\s*:\s*[\"']?(\d+)[\"']?\s*$", t)
                    if m:
                        target = m.group(1)
                    m = re.match(r"^protocol\s*:\s*[\"']?(\w+)[\"']?\s*$", t)
                    if m:
                        proto = m.group(1)
                push({"line": j + 1, "kind": "long", "raw": lines[j].strip(), "loopback": loopback,
                      "host_ip_line": host_ip_line, "key_indent": key_col,
                      "container": target, "proto": proto})
            elif value.startswith("["):
                scan_flow(j, line.index("["))
            elif value:
                short_entry(value, j)

    for i, full in enumerate(lines):
        line = strip_comment(full)
        if not line.strip():
            continue
        if re.match(r"^\s*(-\s+)?network_mode\s*:\s*[\"']?host[\"']?\s*$", line):
            push({"line": i + 1, "kind": "network-host", "raw": full.strip(), "loopback": False})
            continue
        m = re.match(r"^(\s*)(?:-\s+)?[\"']?ports[\"']?\s*:\s*(.*)$", line)
        if not m:
            continue
        key_indent = len(m.group(1))
        rest = re.sub(r"^&[\w.-]+\s*", "", m.group(2)).strip()
        if rest.startswith("["):
            scan_flow(i, line.index("[", line.index("ports")))
        elif re.match(r"^\*[\w.-]+$", rest):
            a = find_anchor(rest[1:])
            if a < 0:
                push({"line": i + 1, "kind": "short", "raw": rest, "loopback": False})
                continue
            al = strip_comment(lines[a])
            flow_at = al.find("[", al.find("&"))
            if flow_at >= 0:
                scan_flow(a, flow_at)
            else:
                scan_block(a, indent_of(al))
        elif rest == "":
            scan_block(i, key_indent)
        elif rest[:1] in ("$", "\"", "'", "|", ">"):  # ports: ${PORTS}, a string, a block scalar
            push({"line": i + 1, "kind": "unclassifiable", "raw": rest, "loopback": False,
                  "reason": "ports: value is not a list"})
    svc = service_map(lines)
    for e in entries:
        e["service"] = svc[e["line"] - 1] if 0 < e["line"] <= len(svc) else None
    return sorted(entries, key=lambda e: e["line"])


def service_map(lines: list[str]) -> list:
    """Line index -> name of the top-level `services:` child it sits in, else None."""
    out, in_services, child_indent, cur = [], False, -1, None
    for full in lines:
        line = strip_comment(full)
        if line.strip():
            ind = indent_of(line)
            if ind == 0:
                in_services = re.match(r"^services\s*:\s*$", line) is not None
                child_indent, cur = -1, None
            elif in_services:
                if child_indent == -1:
                    child_indent = ind
                if ind == child_indent:
                    m = re.match(r"^\s*([\w.-]+)\s*:", line)
                    cur = m.group(1) if m else None
        out.append(cur if in_services else None)
    return out


QUOTED_KEY = re.compile(r"""^\s*(?:-\s+)?(["'])(?:(?!\1).)*\1\s*:(?:\s|$)""")


def _value_starts_flow_map(line: str) -> bool:
    """True when a key's value or a list item starts a flow mapping `{...}`."""
    q = None
    for i, c in enumerate(line):
        if q:
            if c == q:
                q = None
            continue
        if c in "\"'":
            q = c
        elif c == "{":
            before = line[:i].rstrip()
            return before == "" or before.endswith(":") or before.endswith("-") \
                or before.endswith("[") or before.endswith(",")
    return False


def _has_tag(line: str) -> bool:
    q = None
    for i, c in enumerate(line):
        if q:
            if c == q:
                q = None
            continue
        if c in "\"'":
            q = c
        elif c == "!" and (i == 0 or line[i - 1] in " \t[{,"):
            return True
    return False


def unclassifiable(text: str) -> list[dict]:
    """Structure the line scanner does not understand. Any hit => fail closed."""
    out = []
    first = True
    for i, full in enumerate(text.split("\n")):
        line = strip_comment(full)
        if not line.strip():
            continue
        def hit(reason):
            out.append({"line": i + 1, "kind": "unclassifiable", "raw": full.strip(),
                        "loopback": False, "reason": reason})
        if first and line.lstrip().lstrip("\ufeff")[:1] in "{[":
            hit("JSON / flow-style document")
            break
        first = False
        if _has_tag(line):
            hit("YAML tag (!override, !reset, ...)")
        elif re.match(r"^\s*\?(\s|$)", line):
            hit("complex mapping key '? ...'")
        elif re.match(r"^\s*-\s*$", line):
            hit("'-' alone on its line (item value on the next line)")
        elif QUOTED_KEY.match(line):
            hit("quoted mapping key")
        elif _value_starts_flow_map(line):
            hit("flow mapping {...}")
    return out


def loopback_token(raw: str):
    m = parse_short(raw)
    if not m:
        return None
    q = "'" if raw.startswith("'") else '"'
    return f"{q}127.0.0.1:{m.get('host', '')}:{m['container']}{m['proto']}{q}"


def split_lines(text: str):
    """(lines without '\r', per-line had-CR flags) so CRLF survives a rewrite."""
    raw = text.split("\n")
    cr = [ln.endswith("\r") for ln in raw]
    return [ln[:-1] if c else ln for ln, c in zip(raw, cr)], cr


def migrate_text(text: str):
    """Returns (new_text, changes, unfixable). changes: dicts line/before/after.
    Any unfixable entry means the caller must not write new_text."""
    lines, cr = split_lines(text)
    norm = "\n".join(lines)
    structural = unclassifiable(norm)
    if structural:
        return text, [], structural
    changes, unfixable, inserts, cursor = [], [], [], {}
    for e in scan(norm):
        if e["loopback"]:
            continue
        idx = e["line"] - 1
        if e["kind"] in ("network-host", "unclassifiable"):
            unfixable.append(e)
            continue
        if e["kind"] == "long":
            if e["raw"].startswith("{"):
                unfixable.append(e)
                continue
            if e.get("host_ip_line"):
                hi = e["host_ip_line"] - 1
                before = lines[hi]
                lines[hi] = re.sub(r"(host_ip\s*:\s*)\S+", r"\g<1>127.0.0.1", before, count=1)
                changes.append({"line": e["host_ip_line"], "before": before, "after": lines[hi]})
            else:
                ins = " " * (e.get("key_indent") or 0) + "host_ip: 127.0.0.1"
                inserts.append((idx, ins))
                changes.append({"line": e["line"], "before": lines[idx], "after": lines[idx] + "\n" + ins})
            continue
        token = loopback_token(e["raw"])
        frm = cursor.get(idx, 0)
        at = lines[idx].find(e["raw"], frm)
        if not token or at < 0:
            unfixable.append(e)
            continue
        before = lines[idx]
        lines[idx] = before[:at] + token + before[at + len(e["raw"]):]
        cursor[idx] = at + len(token)
        existing = next((c for c in changes if c["line"] == e["line"] and "\n" not in c["after"]), None)
        if existing:
            existing["after"] = lines[idx]
        else:
            changes.append({"line": e["line"], "before": before, "after": lines[idx]})
    if not changes:
        return text, changes, unfixable
    out = [ln + ("\r" if c else "") for ln, c in zip(lines, cr)]
    for after, ins in sorted(inserts, key=lambda x: -x[0]):
        out.insert(after + 1, ins + ("\r" if cr[after] else ""))
    return "\n".join(out), changes, unfixable


def stamp(now: float) -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.localtime(now))


def read_text(path: str):
    """(text, None) or (None, unfixable-entry) when the file is not UTF-8."""
    with open(path, "rb") as fh:
        data = fh.read()
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError as exc:
        return None, {"line": 0, "kind": "unclassifiable", "raw": str(exc), "loopback": False,
                      "reason": "not UTF-8"}


def write_exclusive(path: str, data: bytes, mode_from: str) -> None:
    """Create path; raise FileExistsError rather than overwrite anything."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
    except BaseException:
        os.unlink(path)
        raise
    shutil.copymode(mode_from, path)


def write_backup(path: str, data: bytes, now: float | None = None) -> str:
    base = f"{path}.bak-{stamp(time.time() if now is None else now)}"
    backup, n = base, 1
    while True:
        try:
            write_exclusive(backup, data, path)
            return backup
        except FileExistsError:
            backup = f"{base}-{n}"
            n += 1


TMP_TAG = ".lo-tmp-"


def write_temp(path: str, data: bytes) -> str:
    """Temp file beside the REAL file (a symlinked compose file is migrated at its
    target, so the rename is atomic there and the link is kept). The name carries
    our PID so a run killed mid-way leaves a temp that sweep_stale_temps can tell
    is orphaned."""
    real = os.path.realpath(path)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(real),
                               prefix=f"{os.path.basename(real)}{TMP_TAG}{os.getpid()}-")
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    shutil.copymode(path, tmp)
    return tmp


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def sweep_stale_temps(path: str) -> list[str]:
    """Remove `<name>.lo-tmp-<pid>-*` temps (and the older `.<name>.lo-tmp-<pid>-*`
    form) left beside `path`'s real file by a run that died: they hold the full
    compose file, inline secrets included. Only our own pattern, only in that one
    directory, only regular files we own, and only when the owning PID is gone."""
    real = os.path.realpath(path)
    d, base = os.path.dirname(real), os.path.basename(real)
    rx = re.compile(r"^\.?" + re.escape(base) + re.escape(TMP_TAG) + r"(\d+)-[A-Za-z0-9_]+$")
    removed = []
    try:
        names = os.listdir(d)
    except OSError:
        return removed
    for name in names:
        m = rx.match(name)
        if not m:
            continue
        pid, full = int(m.group(1)), os.path.join(d, name)
        try:
            st = os.lstat(full)
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            continue
        if pid == os.getpid() or _pid_alive(pid):
            continue
        try:
            os.unlink(full)
            removed.append(full)
        except FileNotFoundError:
            pass
    return removed


# Owner decision 2026-11-29: NO LAN opt-in at launch. The old AUTH_ENABLED +
# ARTH_ADMIN_TOKEN opt-in is gone; such installs are migrated with this message.
NO_LAN_MSG = ("LAN access is not supported at launch; use an SSH tunnel "
              "(ssh -L 4319:127.0.0.1:4319 host) or your own reverse proxy.")
SAFE_EXTERNAL_DRIVERS = {"bridge", "overlay"}          # existing networks
PROJECT_DRIVERS = {"bridge", "overlay", "none"}         # networks compose will create
NETWORK_MODES_OK = {"", "none", "bridge", "default"}
# bridge.name is NOT allowed: on Linux it can attach to a host bridge enslaved to the LAN NIC.
SAFE_NET_OPTS = {"com.docker.network.driver.mtu",
                 "com.docker.network.bridge.enable_icc",
                 "com.docker.network.bridge.enable_ip_masquerade"}
OVERLAY_ONLY_OPTS = {"com.docker.network.driver.overlay.vxlanid_list"}

# Host-daemon sockets (rule 3 of arth-intelligence#268's "Final rules"). A bind of
# any of these, or of a directory above one, hands the container the daemon.
DAEMON_SOCKETS = ("/var/run/docker.sock", "/run/docker.sock",
                  "~/.docker/run/docker.sock", "~/.docker/desktop/docker.sock",
                  f"/run/user/{os.getuid()}/docker.sock",          # rootless Docker
                  "/run/podman/podman.sock", "/run/containerd/containerd.sock",
                  "~/Library/Containers/com.docker.docker/Data/docker.raw.sock")
ROOTLESS = re.compile(r"^/run/user(?:/\d+(?:/docker\.sock)?)?$")
BAD_CAPS = {"SYS_ADMIN", "ALL"}


def docker_config(paths: list[str], project_dir: str | None):
    """(resolved model, None) from `docker compose --profile '*' ... config`, or
    (None, reason). `config -q` validates; `--format json` is what we inspect.
    Every profile is enabled so a `profiles: [debug]` service is not hidden."""
    args = ["docker", "compose", "--profile", "*"]
    if project_dir:
        args += ["--project-directory", project_dir]
    for p in paths:
        args += ["-f", p]
    try:
        r = subprocess.run(args + ["config", "-q"], capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            return None, "docker compose config -q failed: " + (r.stderr or r.stdout).strip()
        r = subprocess.run(args + ["config", "--format", "json"], capture_output=True,
                           text=True, timeout=120)
        if r.returncode != 0:
            return None, "docker compose config --format json failed: " + (r.stderr or r.stdout).strip()
        return json.loads(r.stdout), None
    except FileNotFoundError:
        return None, "docker not found, so the compose files can't be checked"
    except (subprocess.TimeoutExpired, ValueError) as exc:
        return None, f"docker compose config did not complete: {exc}"


def had_old_optin(cfg: dict) -> bool:
    """The removed opt-in (app: AUTH_ENABLED=true + non-empty ARTH_ADMIN_TOKEN).
    Only used to tell the user why their LAN-published engine port was migrated.
    The token is only tested for presence; it is never printed."""
    env = ((cfg.get("services") or {}).get("app") or {}).get("environment") or {}
    if isinstance(env, list):
        env = dict(x.split("=", 1) if "=" in x else (x, None) for x in env)
    tok = env.get("ARTH_ADMIN_TOKEN")
    return env.get("AUTH_ENABLED") == "true" and isinstance(tok, str) and tok.strip() != ""


def _network_inspect(name: str):
    """(driver, options) of an existing network: ("", {}) when Docker says it
    doesn't exist, None when it can't be read (no docker, daemon down, options
    that don't parse, any other error)."""
    try:
        r = subprocess.run(["docker", "network", "inspect", "--format",
                            "{{.Driver}} {{json .Options}}", name],
                           capture_output=True, text=True, timeout=30)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    out = r.stdout.strip()
    if r.returncode == 0 and out:
        drv, _, raw = out.partition(" ")
        try:
            opts = json.loads(raw) if raw else {}
        except ValueError:
            return None
        if opts is None:
            opts = {}
        return (drv, opts) if isinstance(opts, dict) else None
    if re.search(r"(?i)\b(not found|no such network)\b", r.stderr or ""):
        return ("", {})
    return None


def bad_network_options(opts, driver: str = "bridge") -> list[str]:
    """R2 options allow-list (bridge and overlay alike). Anything not explicitly
    safe is refused: on Linux `gateway_mode_*: routed` / `nat-unprotected` can put
    container ports on the LAN even when they are published on 127.0.0.1."""
    bad = []
    for k, v in (opts or {}).items():
        v = "" if v is None else str(v).strip()
        if k in SAFE_NET_OPTS or (k in OVERLAY_ONLY_OPTS and driver == "overlay"):
            continue
        if k in ("com.docker.network.bridge.gateway_mode_ipv4",
                 "com.docker.network.bridge.gateway_mode_ipv6"):
            if v != "nat":
                bad.append(f"{k}={v} (only nat)")
        elif k == "com.docker.network.bridge.host_binding_ipv4":
            if not is_loopback_host(v):
                bad.append(f"{k}={v} (only a loopback address)")
        else:
            bad.append(f"option {k} is not on the allow-list")
    return bad


def lan_networking(cfg: dict, unreadable_ok: bool = False) -> dict:
    """R2, a pure allow-list: service -> reasons it may be attached to the LAN
    outside Docker's NAT.
    - network_mode: only "", none, bridge, default, service:* (inherits X) or
      container:* (must be a service of this file). Any other value is a network
      NAME: it must exist with a readable bridge/overlay driver.
    - every attached network is inspected by its real `name:`. If it exists, its
      driver must be bridge/overlay (so a project network named like an existing
      macvlan is refused). An external network must exist. A project network that
      doesn't exist yet must declare an allowed driver (bridge, overlay, none).
    unreadable_ok (migrate only): when Docker can't be asked (daemon stopped), skip
    the inspect-based checks instead of blocking a loopback rewrite; the start gate
    (verify / up) always runs them, with the daemon up."""
    services, nets = cfg.get("services") or {}, cfg.get("networks") or {}
    why = {}
    for name, svc in services.items():
        r = []
        nm = str(svc.get("network_mode") or "")
        if nm in NETWORK_MODES_OK or nm.startswith("service:"):
            pass
        elif nm == "host":
            r.append("network_mode: host")
        elif nm.startswith("container:"):
            if _service_for(cfg, nm) is None:
                r.append(f"network_mode: {nm} (a container outside this compose file)")
        else:
            ins = _network_inspect(nm)
            drv = None if ins is None else ins[0]
            if drv is None and unreadable_ok:
                pass
            elif not drv:
                r.append(f"network_mode: {nm}: network driver or options can't be read")
            elif drv not in SAFE_EXTERNAL_DRIVERS:
                r.append(f"network_mode: {nm}: driver {drv}")
            else:
                r += [f"network_mode: {nm}: {x}" for x in bad_network_options(ins[1], drv)]
        attached = svc.get("networks") or {}
        for key in (attached if isinstance(attached, (dict, list)) else []):
            nd = nets.get(key) or {}
            real = str(nd.get("name") or key)
            ep = attached.get(key) if isinstance(attached, dict) else None
            if isinstance(ep, dict) and ep.get("driver_opts"):
                r.append(f"network {key}: per-endpoint driver_opts on {name} are not allowed")
            if not nd.get("external"):
                # A project network is judged by its declaration too: if the real
                # network is fine but the declaration isn't, compose recreates it
                # with the declared driver/options.
                d = str(nd.get("driver") or "bridge")
                if d not in PROJECT_DRIVERS:
                    r.append(f"network {key}: driver {d} (allowed: bridge, overlay, none)")
                r += [f"network {key}: {x}" for x in bad_network_options(nd.get("driver_opts"), d)]
            ins = _network_inspect(real)
            drv = None if ins is None else ins[0]
            if drv is None and unreadable_ok:
                continue
            if drv is None:
                r.append(f"network {real}: driver or options can't be read")
            elif drv:
                if drv not in SAFE_EXTERNAL_DRIVERS:
                    r.append(f"network {real}: existing network with driver {drv}")
                else:
                    r += [f"network {real}: existing network {x}" for x in bad_network_options(ins[1], drv)]
            elif nd.get("external"):
                r.append(f"external network {real}: does not exist")
        if r:
            why[name] = r
    changed = True  # service:X inherits X's result
    while changed:
        changed = False
        for name, svc in services.items():
            nm = str(svc.get("network_mode") or "")
            if nm.startswith("service:") and name not in why:
                src = _service_for(cfg, nm)
                if src in why:
                    why[name] = [f"{nm}, which is LAN-attached"]
                    changed = True
    return why


def _norm(p: str) -> str:
    p = os.path.normpath(os.path.expanduser(str(p or "")))
    return "/" if p in ("/", "//") else p


def _daemon_paths() -> set:
    out = set()
    for t in DAEMON_SOCKETS:
        n = _norm(t)
        out.add(n)
        out.add(os.path.realpath(n))  # macOS: /var/run/docker.sock -> ~/.docker/run/...
    return out


def _is_daemon_source(p: str) -> bool:
    """`*.sock`, `*.sock.raw`, `/`, or the socket itself or any directory above it."""
    if not p:
        return False
    n = _norm(p)
    if re.search(r"\.sock(\.raw)?$", n) or n == "/" or ROOTLESS.match(n):
        return True
    return any(t == n or t.startswith(n.rstrip("/") + "/") for t in _daemon_paths())


def _env(svc: dict) -> dict:
    env = svc.get("environment") or {}
    if isinstance(env, list):
        env = dict(x.split("=", 1) if "=" in x else (x, "") for x in env)
    return env


def host_daemon_reasons(cfg: dict, svc: dict) -> list[str]:
    """Why this service, on its own, can control the host (empty if it can't)."""
    why, top = [], cfg.get("volumes") or {}
    for v in svc.get("volumes") or []:
        if isinstance(v, str):
            parts = v.split(":")
            src, dst = parts[0], (parts[1] if len(parts) > 1 else "")
            kind = "bind" if src.startswith(("/", "~", ".")) else "volume"
        else:
            src, dst, kind = v.get("source") or "", v.get("target") or "", v.get("type") or ""
        if re.search(r"\.sock$", _norm(dst)) if dst else False:
            why.append(f"mounts a socket at {dst}")
        elif kind == "bind" and _is_daemon_source(src):
            why.append(f"bind-mounts {src}")
        elif kind == "volume" and src in top:
            dev = ((top[src] or {}).get("driver_opts") or {}).get("device")
            if dev and _is_daemon_source(dev):
                why.append(f"volume {src} is a bind of {dev}")
    for kind in ("secrets", "configs"):
        defs = cfg.get(kind) or {}
        for ref in svc.get(kind) or []:
            name = ref.get("source") if isinstance(ref, dict) else str(ref)
            f = (defs.get(name) or {}).get("file") if name else None
            if f and _is_daemon_source(f):
                why.append(f"{kind[:-1]} {name} is file {f}")
    if svc.get("privileged") is True:
        why.append("privileged: true")
    for k in ("pid", "ipc"):
        if svc.get(k) == "host":
            why.append(f"{k}: host")
    caps = {str(c).upper().removeprefix("CAP_") for c in svc.get("cap_add") or []}
    if caps & BAD_CAPS:
        why.append("cap_add " + ",".join(sorted(caps & BAD_CAPS)))
    if svc.get("devices"):
        why.append(f"devices: {len(svc['devices'])} host device(s)")
    dh = str(_env(svc).get("DOCKER_HOST") or "").strip().lower()
    if dh.startswith(("tcp://", "ssh://")):
        why.append(f"DOCKER_HOST={dh.split('://')[0]}://...")
    return why


def _service_for(cfg: dict, ref: str):
    """volumes_from / network_mode target -> service name, or None if it is a
    container outside this compose model."""
    services = cfg.get("services") or {}
    ref = re.sub(r":(ro|rw)$", "", str(ref))
    if ref.startswith("container:"):
        cname = ref[len("container:"):]
        for n, sv in services.items():
            if sv.get("container_name") == cname:
                return n
        return None
    if ref.startswith("service:"):
        ref = ref[len("service:"):]
    return ref if ref in services else None


def daemon_capable(cfg: dict) -> dict:
    """service -> reasons, following volumes_from to a fixpoint. A volumes_from
    container outside the model can't be inspected, so it counts (fail closed)."""
    services = cfg.get("services") or {}
    why = {n: host_daemon_reasons(cfg, sv) for n, sv in services.items()}
    changed = True
    while changed:
        changed = False
        for n, sv in services.items():
            for ref in sv.get("volumes_from") or []:
                src = _service_for(cfg, ref)
                if src is None:
                    reason = f"volumes_from {ref} (a container outside this compose file)"
                elif why.get(src) and not any(w.startswith(f"volumes_from {src}") for w in why[n]):
                    reason = f"volumes_from {src} (which {why[src][0]})"
                else:
                    continue
                if reason not in why[n]:
                    why[n].append(reason)
                    changed = True
    return {n: w for n, w in why.items() if w}


def inspect_resolved(cfg: dict, unreadable_ok: bool = False) -> dict:
    """R1: everything published beyond loopback (all disallowed: there is no
    opt-in). R2: LAN-attached networking. R4 (defence in depth): exposed services
    that can control the host. A service on `network_mode: service:X` /
    `container:X` is exposed when X is (an unknown container counts)."""
    services = cfg.get("services") or {}
    exposed, sock, exposed_svcs = [], [], set()
    for name, svc in services.items():
        mine = []
        for port in svc.get("ports") or []:
            hip = str(port.get("host_ip") or "")
            if hip and is_loopback_host(hip):
                continue
            pub = port.get("published") or "(ephemeral)"
            mine.append(f"{name}: {hip or 'all interfaces'}:{pub}->{port.get('target')}"
                        f"/{port.get('protocol') or 'tcp'}")
        exposed += mine
        if mine or svc.get("network_mode") == "host":
            exposed_svcs.add(name)
    lan = lan_networking(cfg, unreadable_ok)
    lan_list = [f"{n}: {w}" for n, ws in lan.items() for w in ws]
    exposed_svcs |= set(lan)
    shared = {}
    changed = True
    while changed:
        changed = False
        for name, svc in services.items():
            nm = str(svc.get("network_mode") or "")
            if name in exposed_svcs or not nm.startswith(("service:", "container:")):
                continue
            src = _service_for(cfg, nm)
            if src is None or src in exposed_svcs:
                exposed_svcs.add(name)
                shared[name] = nm
                changed = True
    for name, reasons in daemon_capable(cfg).items():
        if name in exposed_svcs:
            for w in reasons:
                if w.startswith("DOCKER_HOST"):
                    kind = "can drive the host Docker daemon"
                elif w.startswith(("bind-mounts", "mounts a socket", "volume ", "volumes_from",
                                   "secret ", "config ")):
                    kind = "mounts the Docker socket (host-root-equivalent)"
                else:
                    kind = "has host-level privileges"
                sock.append(f"{name}: {kind}: {w}, and is reachable beyond 127.0.0.1")
    return {"exposed": exposed, "disallowed": exposed + lan_list, "sock": sock, "lan": lan_list}


def problems(cfg: dict, unreadable_ok: bool = False) -> list[str]:
    ins = inspect_resolved(cfg, unreadable_ok)
    return ins["disallowed"] + ins["sock"]


def _replace_all(todo: list, temps: dict) -> None:
    """Rename every validated temp over its real file. If any rename fails, the
    files already replaced are put back from their original bytes."""
    done = []
    try:
        for p in todo:
            real = os.path.realpath(p["file"])
            os.replace(temps[p["file"]], real)
            del temps[p["file"]]
            done.append((p, real))
    except BaseException as original:
        for p, real in reversed(done):
            try:
                tmp = write_temp(p["file"], p["text"].encode("utf-8"))
                os.replace(tmp, real)
            except BaseException as rb:  # report, but re-raise the ORIGINAL failure
                print(f"ERROR: rollback of {p['file']} failed too ({rb}); restore it from its backup",
                      file=sys.stderr)
        raise original


def _link_escapes(path: str) -> bool:
    """A symlinked compose file whose target is outside the link's directory."""
    if not os.path.islink(path):
        return False
    d = os.path.realpath(os.path.dirname(os.path.abspath(path)))
    return not os.path.realpath(path).startswith(d.rstrip("/") + "/")


def migrate_files(files: list[str], now: float | None = None):
    """All-or-nothing over the compose set, and Docker always has the last word.
    A file the scanner can't classify (or can't fully fix) is never rewritten;
    Docker's parse of the whole set decides (owner decision 2026-11-29).
    Returns dict: plan, blocked (not rewritten), backups, error (rc 4: docker
    can't load or validate), problems (rc 3: resolved model still exposed, or a
    symlink that leaves the directory), had_optin (the removed opt-in was set)."""
    res = {"plan": [], "blocked": {}, "backups": {}, "error": None, "problems": [],
           "had_optin": False}
    if not files:
        return res
    project_dir = os.path.dirname(os.path.abspath(files[0]))
    escaping = [f for f in files if _link_escapes(f)]  # first: nothing outside is read, swept or parsed
    if escaping:
        res["problems"] = [f"{f}: symlink to {os.path.realpath(f)}, which is outside "
                           f"{os.path.dirname(os.path.abspath(f))}; refused (not read, not rewritten)"
                           for f in escaping]
        return res
    for f in files:
        sweep_stale_temps(f)
    before, err = docker_config(files, project_dir)
    if err:
        res["error"] = "the installed files can't be loaded: " + err
        return res
    res["had_optin"] = had_old_optin(before)
    for f in files:
        text, rerr = read_text(f)
        if rerr:
            res["blocked"][f] = [rerr]
            continue
        new, changes, unfixable = migrate_text(text)
        if unfixable:
            res["blocked"][f] = unfixable
            changes, new = [], text
        res["plan"].append({"file": f, "text": text, "new": new, "changes": changes})
    todo = [p for p in res["plan"] if p["changes"]]
    temps = {}
    try:
        for p in todo:
            temps[p["file"]] = write_temp(p["file"], p["new"].encode("utf-8"))
        after, err = docker_config([temps.get(f, f) for f in files], project_dir) if todo else (before, None)
        if err:
            res["error"] = ("the migrated files are not valid compose: " if todo else "") + err
            return res
        res["problems"] = problems(after, unreadable_ok=True)
        if res["problems"]:
            return res
        for p in todo:  # changed under us since we read it? then stop, write nothing
            with open(p["file"], "rb") as fh:
                if fh.read() != p["text"].encode("utf-8"):
                    res["error"] = f"{p['file']} changed while migrating; nothing written"
                    return res
        for p in todo:
            res["backups"][p["file"]] = write_backup(p["file"], p["text"].encode("utf-8"), now)
        _replace_all(todo, temps)
        return res
    finally:
        for t in temps.values():
            try:
                os.unlink(t)
            except FileNotFoundError:
                pass


# Overridable so a test run on a developer machine isn't affected by its own stack.
RUNNING_PREFIXES = tuple(p for p in os.environ.get(
    "COMPOSE_LOOPBACK_CONTAINER_PREFIXES", "arthai-,claude-agents-").split(",") if p)


def running_exposed() -> list[str]:
    """Running arthai-* / claude-agents-* containers whose published ports are not
    loopback. Migrating a file does not touch them: with restart: unless-stopped an
    old LAN-bound container comes back on 0.0.0.0 until the stack is recreated.
    Empty when Docker isn't running (nothing is running then either)."""
    try:
        r = subprocess.run(["docker", "ps", "--format", "{{.Names}}\t{{.Ports}}"],
                           capture_output=True, text=True, timeout=30)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    if r.returncode != 0:
        return []
    out = []
    for row in r.stdout.splitlines():
        name, _, ports = row.partition("\t")
        if not name.startswith(RUNNING_PREFIXES):
            continue
        for m in ports.split(","):
            m = m.strip()
            if "->" not in m:
                continue  # exposed but not published
            host = m.split("->", 1)[0].rsplit(":", 1)[0]
            if not is_loopback_host(host):
                out.append(f"{name}: running with {m}")
    return out


def verify(files: list[str], check_running: bool = True) -> int:
    """Start gate: Docker's resolved model of EXACTLY these files. 0 = safe to
    start, 3 = refused (published beyond loopback, LAN-attached networking, a
    host-control service behind either, a symlink leaving the directory, or a
    running arthai-*/claude-agents-* container still published beyond loopback),
    4 = Docker can't load them. Run it on the same list right before every up."""
    missing = [f for f in files if not os.path.isfile(f)]
    if missing or not files:
        print(f"ERROR: verify needs existing files; missing: {' '.join(missing) or '(none given)'}")
        return 4
    escaping = [f for f in files if _link_escapes(f)]
    if escaping:
        for f in escaping:
            print(f"ERROR: {f} is a symlink to {os.path.realpath(f)}, outside "
                  f"{os.path.dirname(os.path.abspath(f))}; refused.")
        return 3
    cfg, err = docker_config(files, os.path.dirname(os.path.abspath(files[0])))
    if err:
        print(f"ERROR: not safe to start: {err}")
        return 4
    found = problems(cfg)
    if had_old_optin(cfg) and found:
        print("NOTE: " + NO_LAN_MSG)
    if found:
        print_problems(found)
        print("  Not starting: " + " ".join(f"-f {f}" for f in files))
        return 3
    if check_running:
        stale = running_exposed()
        if stale:
            print("WARNING: containers from an older install are still running on a LAN interface:")
            for x in stale:
                print(f"  {x}")
            print("  The files are fine; recreate the stack NOW through the start gate "
                  "(compose-loopback.py up ...), which replaces them.")
            return 3
    return 0


def print_unfixable(path, entries):
    if not entries:
        return
    print(f"WARNING: {path} has entries that can't be migrated automatically "
          "(nothing was changed):")
    for e in entries:
        why = f"  [{e['reason']}]" if e.get("reason") else ""
        print(f"  {e['line']}: {e['raw']}{why}")
    print("  Edit them to bind 127.0.0.1 (remove network_mode: host; prefix ports with "
          "127.0.0.1:), then re-run.")


def print_problems(items):
    print("WARNING: docker compose config shows the stack would still be reachable "
          "beyond 127.0.0.1 (nothing was changed):")
    for d in items:
        print(f"  {d}")
    print("  Everything must publish on 127.0.0.1 only. " + NO_LAN_MSG)


def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[1] not in ("check", "migrate", "verify", "up"):
        print("usage: compose-loopback.py migrate|verify|up|check FILE...", file=sys.stderr)
        return 2
    mode = argv[1]
    if mode in ("verify", "check"):  # check is the old name for verify
        return verify(argv[2:])
    if mode == "up":  # the gated start: verify these exact files, then compose up -d
        files = argv[2:]
        rc = verify(files, check_running=False)  # up is what replaces stale containers
        if rc != 0:
            return rc
        args = ["docker", "compose", "--project-directory", os.path.dirname(os.path.abspath(files[0]))]
        for f in files:
            args += ["-f", f]
        print("Starting the stack (gated): " + ", ".join(files))
        try:
            if subprocess.run(args + ["up", "-d"]).returncode != 0:
                return 5
        except FileNotFoundError:
            return 4
        stale = running_exposed()
        if stale:
            print("ERROR: after up, these containers are still published beyond 127.0.0.1:")
            for x in stale:
                print(f"  {x}")
            return 3
        return 0
    files = [f for f in argv[2:] if os.path.isfile(f) or os.path.islink(f)]
    r = migrate_files(files)
    if r["error"]:
        print(f"ERROR: not migrated, nothing was changed. {r['error']}")
        return 4
    if r["problems"]:
        for f, entries in r["blocked"].items():
            print_unfixable(f, entries)
        print_problems(r["problems"])
        return 3
    for f, entries in r["blocked"].items():
        print(f"NOTE: {f} was accepted on Docker's parse (loopback only), not rewritten: "
              f"{len(entries)} entr{'y' if len(entries) == 1 else 'ies'} the line scanner "
              "can't classify. It is re-checked before every start.")
    migrated = False
    for p in r["plan"]:
        if not p["changes"]:
            continue
        migrated = True
        print(f"WARNING: {p['file']} published ports on every interface (LAN-reachable, auth off by default).")
        print(f"  Migrated to 127.0.0.1 - backup: {r['backups'][p['file']]}")
        for c in p["changes"]:
            print(f"  - {c['line']}: {c['before'].strip()}")
            for a in c["after"].split("\n"):
                print(f"  + {c['line']}: {a.strip()}")
    if migrated and r["had_optin"]:
        print("NOTE: " + NO_LAN_MSG)
    return 10 if migrated else 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except OSError as exc:  # filesystem errors are reported, never a traceback; fail closed
        print(f"ERROR: not changed, not safe to start: {exc}")
        sys.exit(4)
