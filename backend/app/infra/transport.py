"""How a collection script reaches a server.

LocalTransport  "this server": the machine the backend runs on (in Docker: what the backend container sees: host-wide CPU,
                memory, disks and network, but only the container's own processes). No credentials, no network.
SshTransport    any Linux over SSH (asyncssh, imported only when used). ONE connection per server, kept open and reused: a cycle
                is one exec channel on it (no new handshake), with keepalives, a command timeout and an output cap.

Security:
- Host keys are pinned. The first test shows the fingerprint; it is saved only when an administrator approves it, and a
  different key later stops collection with "host key changed" (never accepted silently).
- Legacy algorithms (CentOS 5/6 era: ssh-rsa with SHA-1, diffie-hellman-group1/14-sha1, CBC ciphers, hmac-sha1/md5) are only
  offered for servers an administrator marked "legacy", for that connection alone; every other connection negotiates the
  modern set. Nothing global is weakened.
- Passwords and keys are decrypted only in this process, at connect time, and never leave the server.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import socket
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

MAX_OUTPUT = 8 * 1024 * 1024           # a cycle's output is capped: a runaway /proc listing cannot exhaust memory

MODERN = {
    "kex_algs": ["curve25519-sha256", "curve25519-sha256@libssh.org", "ecdh-sha2-nistp256", "ecdh-sha2-nistp384", "ecdh-sha2-nistp521",
                 "diffie-hellman-group16-sha512", "diffie-hellman-group18-sha512", "diffie-hellman-group14-sha256", "diffie-hellman-group-exchange-sha256"],
    "server_host_key_algs": ["ssh-ed25519", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521", "rsa-sha2-512", "rsa-sha2-256"],
    "encryption_algs": ["chacha20-poly1305@openssh.com", "aes256-gcm@openssh.com", "aes128-gcm@openssh.com", "aes256-ctr", "aes192-ctr", "aes128-ctr"],
    "mac_algs": ["hmac-sha2-256-etm@openssh.com", "hmac-sha2-512-etm@openssh.com", "hmac-sha2-256", "hmac-sha2-512"],
}
# Added AFTER the modern ones for a legacy host: the strongest both sides know still wins.
LEGACY_EXTRA = {
    "kex_algs": ["diffie-hellman-group14-sha1", "diffie-hellman-group-exchange-sha1", "diffie-hellman-group1-sha1"],
    "server_host_key_algs": ["ssh-rsa", "ssh-dss"],
    "encryption_algs": ["aes256-cbc", "aes192-cbc", "aes128-cbc", "3des-cbc"],
    "mac_algs": ["hmac-sha1", "hmac-md5"],
    "signature_algs": ["ssh-rsa", "ssh-dss"],                  # an RSA key signing with SHA-1, for servers that know nothing newer
}
MODERN["signature_algs"] = ["ssh-ed25519", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521", "rsa-sha2-512", "rsa-sha2-256"]
PROFILES = ("modern", "legacy")

# Time allowed per profile. Connecting = the TCP connect; logging in = banner, key exchange and authentication, which an old or busy
# server can be slow at (sshd with UseDNS waits for a reverse DNS lookup that times out on an offline network before it even asks for the
# password). Legacy servers get more of both. A connection that gets no answer or is reset is tried again, with more time each try;
# a refusal (wrong password, unknown algorithm, changed host key, bad address) is never retried. Environment overrides:
# INFRA_SSH_CONNECT_S, INFRA_SSH_LOGIN_S, INFRA_SSH_LEGACY_CONNECT_S, INFRA_SSH_LEGACY_LOGIN_S, INFRA_SSH_RETRIES.
def _env_f(name: str, default: float) -> float:
    try:
        return max(1.0, float(os.getenv(name, default)))
    except ValueError:
        return default


TIMEOUTS = {"modern": (_env_f("INFRA_SSH_CONNECT_S", 10), _env_f("INFRA_SSH_LOGIN_S", 30)),
            "legacy": (_env_f("INFRA_SSH_LEGACY_CONNECT_S", 20), _env_f("INFRA_SSH_LEGACY_LOGIN_S", 60))}
RETRIES = int(_env_f("INFRA_SSH_RETRIES", 2)) if os.getenv("INFRA_SSH_RETRIES") != "0" else 0
TRANSIENT = ("timeout", "reset")                  # worth another try: no answer in time, the connection dropped during the handshake


def algorithms(profile: str) -> Dict[str, List[str]]:
    """The algorithm lists offered to a server: the modern set, plus the legacy extras only for a legacy server."""
    if profile not in PROFILES:
        raise ValueError("unknown SSH profile")
    out = {k: list(v) for k, v in MODERN.items()}
    if profile == "legacy":
        for k, v in LEGACY_EXTRA.items():
            out[k] += v
    return out


class TransportError(Exception):
    """A failure with a stage and a code the interface explains (dns, refused, timeout, auth, hostkey_changed, ...)."""

    def __init__(self, code: str, message: str, stage: str = "connect"):
        super().__init__(message)
        self.code, self.message, self.stage = code, message, stage


@dataclass
class Target:
    host: str
    port: int = 22
    addr: str = ""                     # the address the access check vetted: connected to instead of resolving `host` again
    username: str = ""
    password: str = ""
    private_key: str = ""
    passphrase: str = ""
    profile: str = "modern"
    host_key: str = ""                 # pinned "SHA256:..." fingerprint; empty = not approved yet (test mode only)
    connect_timeout: float = 0.0       # 0 = the profile's (TIMEOUTS)
    login_timeout: float = 0.0         # 0 = the profile's
    retries: int = -1                  # -1 = RETRIES; a connection test passes 1
    command_timeout: float = 20.0
    jump: Optional["Target"] = None
    extra: Dict[str, Any] = field(default_factory=dict)


def fingerprint(key_bytes: bytes) -> str:
    """OpenSSH-style SHA256 fingerprint of a public key blob."""
    return "SHA256:" + base64.b64encode(hashlib.sha256(key_bytes).digest()).decode().rstrip("=")


class LocalTransport:
    kind = "local"

    def __init__(self, command_timeout: float = 20.0):
        self.command_timeout = command_timeout

    async def run(self, script: str, timeout: Optional[float] = None) -> str:
        proc = await asyncio.create_subprocess_exec("/bin/sh", "-c", script, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                                                    stdin=asyncio.subprocess.DEVNULL)
        async def _read() -> bytes:
            buf = bytearray()
            while len(buf) < MAX_OUTPUT:
                chunk = await proc.stdout.read(65536)
                if not chunk:
                    break
                buf += chunk
            return bytes(buf[:MAX_OUTPUT])
        try:
            out = await asyncio.wait_for(_read(), timeout or self.command_timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise TransportError("timeout", "the collection took too long", "command")
        if proc.returncode is None:
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
        return out.decode("utf-8", "replace")

    async def close(self) -> None:
        return None

    async def info(self) -> Dict[str, Any]:
        return {"transport": "local"}


def _classify(e: BaseException) -> TransportError:
    """An exception from the network / asyncssh -> what went wrong, in words a person can act on."""
    if isinstance(e, TransportError):
        return e
    name, msg = type(e).__name__, str(e) or type(e).__name__
    low = msg.lower()
    if isinstance(e, socket.gaierror):
        return TransportError("dns", f"the host name cannot be resolved ({msg})", "dns")
    if isinstance(e, ConnectionRefusedError):
        return TransportError("refused", "the port refused the connection: wrong port, or no SSH server there", "tcp")
    if isinstance(e, (asyncio.TimeoutError, TimeoutError)):
        return TransportError("timeout", "no answer in time: a firewall dropping packets, a wrong address, or the server is down", "tcp")
    if isinstance(e, OSError) and ("unreachable" in low or "no route" in low):
        return TransportError("unreachable", f"the network cannot reach the host ({msg})", "tcp")
    if "PermissionDenied" in name or "permission denied" in low or "auth" in low and "fail" in low:
        return TransportError("auth", "the server refused the user name, password or key", "auth")
    if "KeyExchangeFailed" in name or "no matching" in low or "algorithm" in low and ("unsupported" in low or "no " in low):
        return TransportError("algorithms", "no SSH algorithm in common: an old server may need the Legacy compatibility profile", "handshake")
    if "HostKeyNotVerifiable" in name or "host key" in low:
        return TransportError("hostkey", msg, "hostkey")
    if "KeyImportError" in name or "passphrase" in low:
        return TransportError("key", f"the private key cannot be read: {msg}", "auth")
    if isinstance(e, ConnectionResetError) or "connection lost" in low or "disconnect" in low:
        return TransportError("reset", f"the server closed the connection ({msg})", "handshake")
    return TransportError("error", msg[:300], "connect")


def _supported(asyncssh, algs: Dict[str, List[str]]) -> Dict[str, List[str]]:
    """Keep only what this asyncssh / cryptography build implements (an unknown name would make asyncssh refuse the options)."""
    import importlib
    mod = lambda m, f: (lambda: getattr(importlib.import_module(f"asyncssh.{m}"), f)())  # noqa: E731
    have = {
        "kex_algs": mod("kex", "get_kex_algs"), "encryption_algs": mod("encryption", "get_encryption_algs"), "mac_algs": mod("mac", "get_mac_algs"),
        "server_host_key_algs": mod("public_key", "get_public_key_algs"), "signature_algs": mod("public_key", "get_public_key_algs"),
    }
    out = {}
    for k, names in algs.items():
        try:
            known = {a.decode() if isinstance(a, bytes) else a for a in have[k]()}
            out[k] = [n for n in names if n in known] or names
        except Exception:
            out[k] = names
    return out


class SshTransport:
    """One reusable SSH connection. Not thread-safe; the engine runs one cycle per server at a time."""
    kind = "ssh"

    def __init__(self, target: Target, on_hostkey: Optional[Callable[[str, str], Awaitable[None]]] = None):
        self.t = target
        self.conn = None
        self._jump = None
        self._seen: Dict[str, str] = {}                             # algorithm + fingerprint the server offered
        self.server_version = ""
        self._lock = asyncio.Lock()

    @staticmethod
    def _times(target: Target, attempt: int = 0) -> Tuple[float, float]:
        """(connect, login) seconds for this try: the profile's (or the target's own), doubled on each retry, at most 4x."""
        c0, l0 = TIMEOUTS.get(target.profile, TIMEOUTS["modern"])
        k = min(4, 2 ** attempt)
        return (target.connect_timeout or c0) * k, (target.login_timeout or l0) * k

    def _options(self, asyncssh, target: Target, attempt: int = 0):
        algs = _supported(asyncssh, algorithms(target.profile))
        ct, lt = self._times(target, attempt)
        # known_hosts=() (not None: None would switch host key checking OFF): nothing is trusted from a file, every key goes
        # through validate_host_public_key below, which compares it with the pinned fingerprint
        kw: Dict[str, Any] = dict(username=target.username, port=target.port, known_hosts=(), connect_timeout=ct,
                                  login_timeout=lt, keepalive_interval=30, keepalive_count_max=3,
                                  agent_path=None, client_keys=None, password=None, preferred_auth=[])
        kw.update(algs)
        if target.private_key:
            try:
                key = asyncssh.import_private_key(target.private_key, target.passphrase or None)
            except Exception as e:
                raise TransportError("key", f"the private key cannot be read: {e}", "auth")
            kw["client_keys"] = [key]
            kw["preferred_auth"].append("publickey")
        if target.password:
            kw["password"] = target.password
            kw["preferred_auth"] += ["password", "keyboard-interactive"]
        if not kw["preferred_auth"]:
            raise TransportError("auth", "no password or key is configured", "auth")
        return kw

    async def _open(self, asyncssh, target: Target, tunnel=None):
        """Opens the connection, trying again after a transient failure (no answer, reset) with more time; anything else fails at once."""
        tries = 1 + (RETRIES if target.retries < 0 else max(0, target.retries))
        for attempt in range(tries):
            try:
                return await self._open_once(asyncssh, target, tunnel, attempt)
            except TransportError as e:
                if e.code not in TRANSIENT or attempt == tries - 1:
                    if attempt and e.code in TRANSIENT:
                        e.message += f" (tried {attempt + 1} times, up to {self._times(target, attempt)[1]:g} s to log in)"
                    raise
                await asyncio.sleep(min(5.0, 1.0 + 2 * attempt))

    async def _open_once(self, asyncssh, target: Target, tunnel, attempt: int):
        seen: Dict[str, str] = {}
        if target is self.t:
            self._seen = seen                                        # read by `seen_key` even when the connection fails

        class _Client(asyncssh.SSHClient):
            def validate_host_public_key(self, host, addr, port, key):  # noqa: N802 (asyncssh API)
                try:
                    fp = key.get_fingerprint("sha256")
                except Exception:
                    fp = fingerprint(key.public_data)
                seen["alg"], seen["fp"] = key.get_algorithm(), fp
                # pinned key: must match; nothing pinned (connection test): accepted for THIS call only, the caller decides
                return (not target.host_key) or fp == target.host_key

        kw = self._options(asyncssh, target, attempt)
        try:
            # the vetted address, not the name: a second DNS answer (rebinding) cannot send the connection elsewhere. Through a
            # jump host the jump host would resolve the name itself, so the address matters there too. The host key is still
            # checked against the fingerprint pinned for this server, whatever address it is reached on.
            conn, _ = await asyncio.wait_for(asyncssh.create_connection(_Client, target.addr or target.host, tunnel=tunnel, **kw),
                                             kw["connect_timeout"] + kw["login_timeout"] + 5)
        except Exception as e:
            if seen.get("fp") and target.host_key and seen["fp"] != target.host_key:
                raise TransportError("hostkey_changed", f"the server's host key changed: expected {target.host_key}, got {seen['fp']}. "
                                     "Collection stops until an administrator approves the new key.", "hostkey")
            raise _classify(e)
        return conn, seen

    async def connect(self) -> None:
        import asyncssh  # noqa: WPS433 (imported only when SSH is used)
        async with self._lock:
            if self.conn is not None:
                return
            tunnel = None
            if self.t.jump is not None:
                self._jump, _ = await self._open(asyncssh, self.t.jump)
                tunnel = self._jump
            self.conn, _ = await self._open(asyncssh, self.t, tunnel)
            try:
                self.server_version = self.conn.get_extra_info("server_version") or ""
            except Exception:
                self.server_version = ""

    @property
    def seen_key(self) -> Optional[Tuple[str, str]]:
        return (self._seen.get("alg", ""), self._seen["fp"]) if self._seen.get("fp") else None

    async def run(self, script: str, timeout: Optional[float] = None) -> str:
        if self.conn is None:
            await self.connect()
        try:
            res = await asyncio.wait_for(self.conn.run("/bin/sh -s", input=script, check=False, encoding="utf-8", errors="replace"),
                                         timeout or self.t.command_timeout)
        except asyncio.TimeoutError:
            raise TransportError("timeout", "the collection took too long on the server", "command")
        except Exception as e:
            await self.close()                                       # a broken connection is reopened next cycle
            raise _classify(e)
        out = res.stdout or ""
        if len(out) > MAX_OUTPUT:
            out = out[:MAX_OUTPUT]
        return out

    async def open_shell(self, cols: int, rows: int):
        """An interactive login shell with a pseudo-terminal (the Terminal view). Returns the asyncssh process."""
        if self.conn is None:
            await self.connect()
        return await self.conn.create_process(term_type="xterm-256color", term_size=(cols, rows), encoding=None)

    async def close(self) -> None:
        for c in (self.conn, self._jump):
            if c is not None:
                try:
                    c.close()
                    await asyncio.wait_for(c.wait_closed(), 3)
                except Exception:
                    pass
        self.conn = self._jump = None

    async def info(self) -> Dict[str, Any]:
        return {"transport": "ssh", "server_version": self.server_version, "host_key": self.seen_key[1] if self.seen_key else "",
                "host_key_alg": self.seen_key[0] if self.seen_key else ""}


async def tcp_probe(host: str, port: int, timeout: float) -> float:
    """Stage 1-2 of a connection test: name resolution and a TCP connect, timed (ms)."""
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    try:
        infos = await asyncio.wait_for(loop.getaddrinfo(host, port, type=socket.SOCK_STREAM), timeout)
    except socket.gaierror as e:
        raise TransportError("dns", f"the host name cannot be resolved ({e})", "dns")
    except asyncio.TimeoutError:
        raise TransportError("dns", "the name lookup timed out", "dns")
    last: Optional[BaseException] = None
    for fam, typ, proto, _, addr in infos[:4]:
        try:
            r, w = await asyncio.wait_for(asyncio.open_connection(addr[0], port), timeout)
            ms = round((loop.time() - t0) * 1000, 1)
            banner = b""
            try:
                banner = await asyncio.wait_for(r.readline(), min(2.0, timeout))
            except asyncio.TimeoutError:
                pass
            w.close()
            if not banner.startswith(b"SSH-"):                       # SSH servers speak first: silence or other text is not SSH
                raise TransportError("not_ssh", f"something answers on port {port}, but it is not an SSH server", "tcp")
            return ms
        except TransportError:
            raise
        except BaseException as e:  # noqa: BLE001
            last = e
    raise _classify(last or TimeoutError())
