#!/usr/bin/env python3
"""
lmstudio_state.py — which LM Studio version is serving a local endpoint,
read from LM Studio's own state files. Stdlib only, no shell-out (T24), never
raises: every failure is (None, the exact reason).

Imported by provider_registry.py (probe / admission / generate) and by
arth_proxy.py (the health line re-derives the current key with local reads
only). Never run on its own.

Why it exists: local conformance evidence is evidence about one runtime
VERSION. Measured 2026-11-29: cand-inkling2 FAILed system_prompt_under_load
on LM Studio 0.4.18 and passed 7/7 on 0.4.29. LM Studio has no HTTP version
endpoint (12 paths probed live on 0.4.29; real llmster 0.1.2-1 does not serve
GET /lms-status either), so the version comes from these files under LM
Studio's home — and is trusted only once they are tied to the process that is
actually LISTENING on the endpoint's port:

  .internal/http-server-config.json     {"port": 1234, ...}
  .internal/http-server.json            {"pid": <serving pid>, "port": <internal API port>}
  .internal/llmster-pid.lock            "<pid>" (fallback only)
  .internal/historical-version-info.json targetHistories[{target, lastRecordedAppVersion,
                                         lastRecordedAppBuildVersion}] — target "lmstudio"
                                         (desktop app) or "daemon" (headless llmster)
  .internal/backend-preferences-v2.json formatDefaults{format: engine-id}, versions{engine-id: ver}
  .internal/app-install-location.json   (macOS app) {"path": ".../LM Studio.app/Contents/MacOS/LM Studio"}

Key: "<app>/<engine-id>@<engine-version>", app = "<ver>+<build>" for the
desktop app, "llmster@<ver>+<build>" for the daemon. Exact match only — a
build-only bump (+2 -> +3) or an engine-only update is a new key and forces a
re-probe (owner decision 2026-11-29: the engine is part of the key).

Verified, and the ONLY two paths that produce a key: macOS LM Studio.app
0.4.29+2 (live) and Linux headless llmster 0.1.2-1 aarch64 (real install,
owner-authorised container 2026-11-29). Every unverified path is refused, not
approximated (owner decision 2026-11-29): LM Studio desktop on Linux
(AppImage), headless llmster on macOS, and GET /lms-status (served by neither
real install) — there is no code path for them.

TRUST MODEL (owner decision 2026-11-29). The version key is EVIDENCE
INTEGRITY, not a security boundary: it stops conformance evidence measured on
one runtime version from being counted for another. A hostile or odd process
already running on the user's machine is OUT OF SCOPE — one could forge these
files, or listen on the port, regardless. The listener tie exists so honest
mistakes (stale state files, a reused pid, a different server on the port)
give "undetectable" instead of a wrong key.
"""
from __future__ import annotations

import json
import os
import socket
import stat
import sys
from pathlib import Path

FORMAT_KEY = {"gguf": "gguf", "mlx": "safetensors"}   # /api/v0/models compatibility_type -> formatDefaults key

# Platforms whose engine-version source (backend-preferences-v2.json) has been
# seen on a real install: macOS (live, LM Studio.app 0.4.29+2) and Linux (real
# llmster 0.1.2-1: {"formatDefaults": {"gguf": "llama.cpp-linux-arm64"},
# "versions": {"llama.cpp-linux-arm64": "2.83.0"}}). Anything else is refused.
ENGINE_SOURCE_VERIFIED = {"darwin", "linux"}

TARGET_LABEL = {"lmstudio": "", "daemon": "llmster@"}

READ_CAP = 1 << 20   # 1 MiB — every state file above is well under 64 KiB


def read_json(path: Path):
    """Parsed JSON of a REGULAR file of at most READ_CAP bytes, else None.
    A FIFO, a device (e.g. a symlink to /dev/zero) or an oversized file is
    'absent', never read."""
    raw = read_bytes(path)
    if raw is None:
        return None
    try:
        return json.loads(raw.decode())
    except Exception:   # noqa: BLE001 — unreadable/malformed is "absent"
        return None


def read_bytes(path: Path) -> bytes | None:
    """Bytes of a REGULAR file of at most READ_CAP bytes, else None."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return None
        with open(path, "rb") as fh:
            raw = fh.read(READ_CAP + 1)
        return raw if len(raw) <= READ_CAP else None
    except Exception:   # noqa: BLE001
        return None


def read_text(path: Path) -> str | None:
    raw = read_bytes(path)
    try:
        return raw.decode() if raw is not None else None
    except UnicodeDecodeError:
        return None


def real_user_home() -> Path:
    """LM Studio's state lives under the REAL user's home, not $HOME: the
    toolkit runs with HOME redirected in tests and sandboxes, LM Studio does
    not."""
    import pwd
    return Path(pwd.getpwuid(os.getuid()).pw_dir)


def lmstudio_home(user_home: Path) -> Path:
    """Resolved like lmstudio-js findLMStudioHome.ts: ~/.lmstudio-home-pointer
    (trimmed), else ~/.cache/lm-studio if it exists, else ~/.lmstudio. The
    real Linux llmster install writes the pointer and names ~/.lmstudio."""
    p = (read_text(user_home / ".lmstudio-home-pointer") or "").strip()
    if p:
        return Path(p)
    legacy = user_home / ".cache" / "lm-studio"
    if legacy.is_dir():
        return legacy
    return user_home / ".lmstudio"


# --- which process, listening where --------------------------------------------

def linux_listener_pid_ok(pid: int, port: int, proc_root: Path) -> tuple[bool, str]:
    """Is `pid` the process listening on TCP `port`? /proc/net/tcp{,6} gives
    the LISTEN socket's inode; /proc/<pid>/fd must hold `socket:[inode]`."""
    inodes = set()
    for table in ("tcp", "tcp6"):
        text = None
        try:
            text = (proc_root / "net" / table).read_text()
        except Exception:   # noqa: BLE001
            continue
        for line in text.splitlines()[1:]:
            cols = line.split()
            if len(cols) < 10 or cols[3] != "0A":       # 0A = TCP_LISTEN
                continue
            try:
                if int(cols[1].rsplit(":", 1)[1], 16) == port:
                    inodes.add(cols[9])
            except (ValueError, IndexError):
                continue
    if not inodes:
        return False, f"no LISTEN socket on port {port} in {proc_root}/net/tcp"
    try:
        fds = os.listdir(proc_root / str(pid) / "fd")
    except Exception:   # noqa: BLE001
        return False, f"cannot read {proc_root}/{pid}/fd"
    wanted = {f"socket:[{i}]" for i in inodes}
    for fd in fds:
        try:
            if os.readlink(proc_root / str(pid) / "fd" / fd) in wanted:
                return True, f"pid {pid} holds the port-{port} listen socket"
        except OSError:
            continue
    return False, f"server pid {pid} from LM Studio's state files is not the process listening on port {port}"


def linux_pid_exe(pid: int, proc_root: Path = Path("/proc")) -> str | None:
    try:
        return os.readlink(proc_root / str(pid) / "exe")
    except OSError:
        return None


_LIBPROC = None


def _libproc():
    global _LIBPROC
    if _LIBPROC is None:
        import ctypes
        import ctypes.util
        _LIBPROC = ctypes.CDLL(ctypes.util.find_library("proc") or "/usr/lib/libproc.dylib")
    return _LIBPROC


def darwin_pid_path(pid: int) -> str | None:
    """libproc proc_pidpath — the pid's executable, no shell-out. Verified
    live: pid 19690 -> /Applications/LM Studio.app/Contents/MacOS/LM Studio."""
    try:
        import ctypes
        buf = ctypes.create_string_buffer(4096)
        n = _libproc().proc_pidpath(ctypes.c_int(pid), buf, ctypes.c_uint32(4096))
        return buf.value.decode() if n > 0 else None
    except Exception:   # noqa: BLE001
        return None


# offsetof(socket_fdinfo, psi.soi_kind / psi.soi_proto) and
# offsetof(tcp_sockinfo, tcpsi_state), pinned. Verified live 2026-11-29 on
# macOS arm64: with exactly these offsets LM Studio's pid reads back
# {1234, 41343, 57405} and an ephemeral python listener reads back its port.
LAYOUT_OFFSETS = (256, 264, 80)


def _layout_offsets(socket_fdinfo, socket_info, tcp_sockinfo) -> tuple:
    psi = socket_fdinfo.psi.offset
    return (psi + socket_info.kind.offset, psi + socket_info.proto.offset, tcp_sockinfo.state.offset)


def darwin_listen_ports(pid: int) -> set | None:
    """TCP ports `pid` has in LISTEN, via libproc PROC_PIDLISTFDS +
    PROC_PIDFDSOCKETINFO (struct layouts from <sys/proc_info.h>). None when
    the pid cannot be inspected. Verified live 2026-11-29: LM Studio pid 19690
    -> {1234, 41343, 57405}; a python listener on an ephemeral port reads back
    exactly that port; sizeof(socket_fdinfo) == 792."""
    try:
        import ctypes as c

        class ProcFdInfo(c.Structure):
            _fields_ = [("fd", c.c_int32), ("fdtype", c.c_uint32)]

        class VinfoStat(c.Structure):
            _fields_ = ([("dev", c.c_uint32), ("mode", c.c_uint16), ("nlink", c.c_uint16), ("ino", c.c_uint64),
                         ("uid", c.c_uint32), ("gid", c.c_uint32)]
                        + [(f"t{i}", c.c_int64) for i in range(8)]
                        + [("size", c.c_int64), ("blocks", c.c_int64), ("blksize", c.c_int32), ("flags", c.c_uint32),
                           ("gen", c.c_uint32), ("rdev", c.c_uint32), ("qspare", c.c_int64 * 2)])

        class SockbufInfo(c.Structure):
            _fields_ = [("cc", c.c_uint32), ("hiwat", c.c_uint32), ("mbcnt", c.c_uint32), ("mbmax", c.c_uint32),
                        ("lowat", c.c_uint32), ("flags", c.c_short), ("timeo", c.c_short)]

        class InsiV4(c.Structure):      # struct { u_char in4_tos; } insi_v4
            _fields_ = [("in4_tos", c.c_uint8)]

        class InsiV6(c.Structure):      # struct { uint8_t in6_hlim; int in6_cksum; u_short in6_ifindex; short in6_hops; } insi_v6
            _fields_ = [("in6_hlim", c.c_uint8), ("in6_cksum", c.c_int), ("in6_ifindex", c.c_ushort),
                        ("in6_hops", c.c_short)]

        class InSockinfo(c.Structure):
            _fields_ = [("fport", c.c_int), ("lport", c.c_int), ("gencnt", c.c_uint64), ("flags", c.c_uint32),
                        ("flow", c.c_uint32), ("vflag", c.c_uint8), ("ip_ttl", c.c_uint8), ("rfu_1", c.c_uint32),
                        ("faddr", c.c_uint8 * 16), ("laddr", c.c_uint8 * 16), ("insi_v4", InsiV4),
                        ("insi_v6", InsiV6)]

        class TcpSockinfo(c.Structure):
            _fields_ = [("ini", InSockinfo), ("state", c.c_int), ("timer", c.c_int * 4), ("mss", c.c_int),
                        ("flags", c.c_uint32), ("rfu_1", c.c_uint32), ("tp", c.c_uint64)]

        class SoiProto(c.Union):
            _fields_ = [("pri_in", InSockinfo), ("pri_tcp", TcpSockinfo), ("pad", c.c_uint8 * 528)]

        class SocketInfo(c.Structure):
            _fields_ = [("stat", VinfoStat), ("so", c.c_uint64), ("pcb", c.c_uint64), ("type", c.c_int),
                        ("protocol", c.c_int), ("family", c.c_int), ("options", c.c_short), ("linger", c.c_short),
                        ("state", c.c_short), ("qlen", c.c_short), ("incqlen", c.c_short), ("qlimit", c.c_short),
                        ("timeo", c.c_short), ("error", c.c_ushort), ("oobmark", c.c_uint32), ("rcv", SockbufInfo),
                        ("snd", SockbufInfo), ("kind", c.c_int), ("rfu_1", c.c_uint32), ("proto", SoiProto)]

        class ProcFileinfo(c.Structure):
            _fields_ = [("openflags", c.c_uint32), ("status", c.c_uint32), ("offset", c.c_int64),
                        ("type", c.c_int32), ("guard", c.c_uint32)]

        class SocketFdinfo(c.Structure):
            _fields_ = [("pfi", ProcFileinfo), ("psi", SocketInfo)]

        # Layout pins from <sys/proc_info.h> (arm64 + x86_64 macOS): total
        # size and the three fields this reads. Any drift refuses — never guess.
        if c.sizeof(SocketFdinfo) != 792 or LAYOUT_OFFSETS != _layout_offsets(SocketFdinfo, SocketInfo, TcpSockinfo):
            return None
        lib = _libproc()
        n = lib.proc_pidinfo(c.c_int(pid), 1, c.c_uint64(0), None, 0)        # PROC_PIDLISTFDS
        if n <= 0:
            return None
        arr = (ProcFdInfo * (n // c.sizeof(ProcFdInfo) + 32))()
        n = lib.proc_pidinfo(c.c_int(pid), 1, c.c_uint64(0), arr, c.sizeof(arr))
        if n <= 0:
            return None
        ports = set()
        for fd in arr[: n // c.sizeof(ProcFdInfo)]:
            if fd.fdtype != 2:                                                 # PROX_FDTYPE_SOCKET
                continue
            si = SocketFdinfo()
            if lib.proc_pidfdinfo(c.c_int(pid), fd.fd, 3, c.byref(si), c.sizeof(si)) != c.sizeof(si):
                continue                                                       # PROC_PIDFDSOCKETINFO
            if si.psi.kind == 2 and si.psi.proto.pri_tcp.state == 1:           # SOCKINFO_TCP, TSI_S_LISTEN
                ports.add(socket.ntohs(si.psi.proto.pri_tcp.ini.lport & 0xFFFF))
        return ports
    except Exception:   # noqa: BLE001
        return None


# --- the key --------------------------------------------------------------------

def _history_entry(internal: Path, target: str):
    hist = read_json(internal / "historical-version-info.json")
    targets = hist.get("targetHistories") if isinstance(hist, dict) else None
    targets = [t for t in targets if isinstance(t, dict)] if isinstance(targets, list) else []
    entry = next((t for t in targets if t.get("target") == target), None)
    if entry is None:
        names = sorted(str(t.get("target")) for t in targets)
        return None, f"no {target} entry in historical-version-info.json (targets: {names})"
    v, b = entry.get("lastRecordedAppVersion"), entry.get("lastRecordedAppBuildVersion")
    if not isinstance(v, str) or not v or not isinstance(b, str) or not b:
        return None, "historical-version-info.json carries no app version + build"
    return (v, b), ""


def lmstudio_version(port, model_format, *, user_home: Path | None = None, platform: str | None = None,
                     proc_root: Path = Path("/proc"), pid_path=None, listen_ports=None) -> tuple[str | None, str]:
    """(key, detail) for the LM Studio server listening on `port`, or
    (None, exactly why not). Never raises.

    Trust chain, every link required:
      1. http-server-config.json `port` == the endpoint's port;
      2. http-server.json `pid` (llmster-pid.lock only as a fallback) is alive;
      3. that pid is LISTENING on the port — Linux: /proc/net/tcp inode held by
         /proc/<pid>/fd; macOS: libproc socket info;
      4. that pid's executable is one of the two verified LM Studio servers:
           macOS: inside the recorded <bundle>.app/Contents/ -> target
                  "lmstudio"; the bundle's Info.plist must equal history
           Linux: basename exactly `llmster` -> target "daemon"; its parent
                  dir "<v>-<b>" must equal history "<v>+<b>"
           anything else (python, a "(deleted)" exe, llmster on macOS, the
           Linux AppImage) -> refused;
      5. the engine for the model's format from backend-preferences-v2.json.
    `pid_path` / `listen_ports` are injectable for tests (default: the
    platform's own)."""
    try:
        if not isinstance(port, int) or isinstance(port, bool) or not port:
            return None, "the endpoint has no port"
        platform = platform or sys.platform
        is_linux, is_darwin = platform.startswith("linux"), platform == "darwin"
        if not (is_linux or is_darwin):
            return None, f"reading the LM Studio version is not supported on platform {platform!r}"
        internal = lmstudio_home(user_home or real_user_home()) / ".internal"
        cfg = read_json(internal / "http-server-config.json")
        cfg_port = cfg.get("port") if isinstance(cfg, dict) else None
        if not isinstance(cfg_port, int) or isinstance(cfg_port, bool):
            return None, f"no server port in {internal}/http-server-config.json"
        if cfg_port != port:
            return None, (f"LM Studio's state files describe a server on port {cfg_port}, "
                          f"but the endpoint is on port {port}")
        srv = read_json(internal / "http-server.json")
        pid = srv.get("pid") if isinstance(srv, dict) else None
        if not isinstance(pid, int) or isinstance(pid, bool):
            try:
                pid = int((read_text(internal / "llmster-pid.lock") or "").strip())
            except ValueError:
                return None, f"no server pid in {internal}/http-server.json (or llmster-pid.lock)"
        if pid <= 0:
            return None, f"invalid server pid {pid} in LM Studio's state files"
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return None, f"server pid {pid} from LM Studio's state files is not running (stale state files)"
        except PermissionError:
            return None, f"server pid {pid} from LM Studio's state files belongs to another user"

        # 3. listening on the port
        if is_linux:
            tied, why = linux_listener_pid_ok(pid, port, proc_root)
            if not tied:
                return None, why
            exe = (pid_path or (lambda p: linux_pid_exe(p, proc_root)))(pid)
        else:
            ports = (listen_ports or darwin_listen_ports)(pid)
            if ports is None:
                return None, f"cannot inspect server pid {pid}'s sockets (libproc)"
            if port not in ports:
                return None, (f"server pid {pid} from LM Studio's state files is not listening on port {port} "
                              f"(it listens on {sorted(ports) or 'nothing'})")
            exe = (pid_path or darwin_pid_path)(pid)
        if not isinstance(exe, str) or not exe:
            return None, f"cannot resolve server pid {pid}'s executable"

        # 4. which LM Studio server is it — exact allow-list, verified paths only
        name = os.path.basename(exe)
        if is_darwin and name == "llmster":
            return None, (f"server pid {pid} is {exe!r} — headless llmster on macOS is not verified yet, "
                          f"so its version is not read")
        if is_linux and name == "llmster":
            vb, why = _history_entry(internal, "daemon")
            if vb is None:
                return None, why
            ver_dir = os.path.basename(os.path.dirname(exe))
            if ver_dir != f"{vb[0]}-{vb[1]}":
                return None, (f"running llmster is {ver_dir!r} but LM Studio recorded {vb[0]}+{vb[1]} — "
                              f"restart the daemon so the version serving the endpoint is known")
            app = f"{TARGET_LABEL['daemon']}{vb[0]}+{vb[1]}"
        elif is_darwin:
            import plistlib
            loc = read_json(internal / "app-install-location.json")
            rec_exe = loc.get("path") if isinstance(loc, dict) else None
            marker = ".app/Contents/"
            if not isinstance(rec_exe, str) or marker not in rec_exe:
                return None, (f"server pid {pid} is {exe!r}, and LM Studio recorded no app bundle "
                              f"(app-install-location.json) — not an allow-listed LM Studio server")
            bundle = rec_exe.split(marker)[0] + ".app"
            if not exe.startswith(bundle + "/Contents/"):
                return None, (f"server pid {pid} is {exe!r}, which is not inside the recorded LM Studio "
                              f"bundle {bundle!r} — refused")
            vb, why = _history_entry(internal, "lmstudio")
            if vb is None:
                return None, why
            app = f"{vb[0]}+{vb[1]}"
            raw = read_bytes(Path(bundle) / "Contents" / "Info.plist")
            if raw is None:
                return None, f"cannot read {bundle}/Contents/Info.plist"
            plist = plistlib.loads(raw)
            bundle_v = plist.get("CFBundleShortVersionString") if isinstance(plist, dict) else None
            if bundle_v != app:
                return None, (f"installed bundle is {bundle_v} but the running app last recorded {app} — "
                              f"restart LM Studio so the version serving the endpoint is known")
        else:
            return None, (f"server pid {pid} is {exe!r}, not llmster — LM Studio desktop on Linux is not "
                          f"verified yet, so its version is not read")

        # 5. engine
        if not any(platform.startswith(p) for p in ENGINE_SOURCE_VERIFIED):
            return None, (f"engine version not detectable on this platform ({platform}): LM Studio's "
                          f"engine-version source is verified only on macOS and Linux — refused rather than assumed")
        fmt_key = FORMAT_KEY.get(model_format) if isinstance(model_format, str) else None
        if fmt_key is None:
            return None, f"model format {model_format!r} not reported by GET /api/v0/models"
        prefs = read_json(internal / "backend-preferences-v2.json")
        defaults = prefs.get("formatDefaults") if isinstance(prefs, dict) else None
        versions = prefs.get("versions") if isinstance(prefs, dict) else None
        engine = defaults.get(fmt_key) if isinstance(defaults, dict) else None
        engine_v = versions.get(engine) if isinstance(versions, dict) and isinstance(engine, str) else None
        if not isinstance(engine, str) or not isinstance(engine_v, str) or not engine_v:
            return None, f"no {fmt_key} engine + version in backend-preferences-v2.json"
        return f"{app}/{engine}@{engine_v}", f"server pid {pid} on port {port}, LM Studio state files"
    except Exception as exc:   # noqa: BLE001 — fail secure, never crash the caller
        return None, f"LM Studio state files unreadable ({type(exc).__name__})"
