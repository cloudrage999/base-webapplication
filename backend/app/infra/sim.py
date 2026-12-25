"""Remote Access / Infrastructure SIMULATION mode, for development, demos and the test kit only (REMOTE_SIM=1; refused when
ENVIRONMENT=production).

An "SSH" server is simulated on this machine: a sandbox folder per server is its file system (SFTP), a real bash on a
pseudo-terminal is its shell, and monitoring reads this machine's /proc. Everything above the SSH layer is the real code path:
grants, network limits, tickets, host-key approval, audit, the browser terminal and the file browser, drag and drop.
Not a security boundary: the shell is a normal process of the backend user. Never enable it where real users log in.
"""
from __future__ import annotations

import asyncio
import errno
import fcntl
import hashlib
import os
import posixpath
import shutil
import signal
import struct
import termios
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from .transport import LocalTransport, Target, TransportError, fingerprint


def enabled() -> bool:
    return os.getenv("REMOTE_SIM") == "1" and os.getenv("ENVIRONMENT", "").lower() != "production"


ROOT = os.getenv("REMOTE_SIM_ROOT", "/tmp/appbase-remote-sim")
WRONG_PASSWORD = "wrong-password"          # the simulator refuses this password, so the "login failed" path can be tested
SEED = {
    "README.txt": "This is a simulated Linux server (App Base test kit).\nFiles here live in a sandbox folder on the test machine.\n",
    "logs/app.log": "".join(f"2026-12-04 10:{i // 60:02d}:{i % 60:02d} INFO request {1000 + i} completed in {5 + i % 40} ms\n" for i in range(400)),
    "data/inventory.csv": "id,item,location,quantity,unit_cost\n" + "".join(f"{i},ITEM-{i:05d},{'A' if i % 2 else 'B'}-{i % 12:02d},{100 + i},{12.5 + i / 100:.2f}\n" for i in range(1, 2001)),
    "scripts/healthcheck.sh": "#!/bin/sh\necho ok\n",
}


def _box(t: Target) -> str:
    key = f"{t.host}_{t.port}_{t.username or 'user'}".replace("/", "_")
    return os.path.join(ROOT, key)


def _home(t: Target) -> str:
    return f"/home/{t.username or 'user'}"


def _ensure(t: Target) -> str:
    box = _box(t)
    home = box + _home(t)
    if not os.path.isdir(home):
        for d in ("tmp", "var/log", "etc"):
            os.makedirs(os.path.join(box, d), exist_ok=True)
        with open(os.path.join(box, "etc/hostname"), "w") as f:
            f.write(f"sim-{t.host}\n")
        for rel, text in SEED.items():
            p = os.path.join(home, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as f:
                f.write(text)
        os.chmod(os.path.join(home, "scripts/healthcheck.sh"), 0o755)
    return box


class _Reader:
    def __init__(self, fd: int):
        self.fd, self.q, self.done = fd, asyncio.Queue(), False
        asyncio.get_running_loop().add_reader(fd, self._ready)

    def _ready(self) -> None:
        try:
            data = os.read(self.fd, 65536)
        except OSError:
            data = b""
        if not data:
            self.stop()
        self.q.put_nowait(data)

    def stop(self) -> None:
        if not self.done:
            self.done = True
            try:
                asyncio.get_running_loop().remove_reader(self.fd)
            except Exception:
                pass

    async def read(self, n: int = 65536) -> bytes:
        if self.done and self.q.empty():
            return b""
        return await self.q.get()


class _Writer:
    def __init__(self, fd: int):
        self.fd = fd

    def write(self, data: bytes) -> None:
        try:
            os.write(self.fd, data)
        except OSError:
            pass


class _Shell:
    """What remote.ssh_session needs from a process: stdout.read, stdin.write, change_terminal_size, close."""

    def __init__(self, master: int, proc: asyncio.subprocess.Process):
        self.master, self.proc = master, proc
        self.stdout, self.stdin = _Reader(master), _Writer(master)

    def change_terminal_size(self, cols: int, rows: int) -> None:
        try:
            fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        except OSError:
            pass

    def close(self) -> None:
        self.stdout.stop()
        try:
            os.killpg(self.proc.pid, signal.SIGHUP)
        except Exception:
            pass
        try:
            os.close(self.master)
        except OSError:
            pass


def _ctty() -> None:                       # runs in the child: make the pty its controlling terminal (job control works)
    try:
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    except OSError:
        pass


class SimTransport(LocalTransport):
    kind = "ssh"

    def __init__(self, target: Target):
        super().__init__(target.command_timeout)
        self.t = target
        self._seen: Dict[str, str] = {}
        self.conn = self                   # remote._sftp calls tr.conn.start_sftp_client()

    def _key(self) -> Tuple[str, str]:
        return "ssh-ed25519", fingerprint(hashlib.sha256(f"sim:{self.t.host}:{self.t.port}".encode()).digest())

    async def connect(self) -> None:
        alg, fp = self._key()
        self._seen = {"alg": alg, "fp": fp}
        if self.t.host_key and self.t.host_key != fp:
            raise TransportError("hostkey_changed", "the server's host key changed since it was approved", "hostkey")
        if self.t.password == WRONG_PASSWORD:
            raise TransportError("auth", "the server refused the user name, password or key", "auth")
        _ensure(self.t)

    @property
    def seen_key(self) -> Optional[Tuple[str, str]]:
        return (self._seen["alg"], self._seen["fp"]) if self._seen else None

    async def run(self, script: str, timeout: Optional[float] = None) -> str:
        await self.connect()
        return await super().run(script, timeout)

    async def info(self) -> Dict[str, Any]:
        alg, fp = self._key()
        return {"transport": "ssh", "server_version": "SSH-2.0-AppBase_Simulator", "host_key": fp, "host_key_alg": alg}

    async def open_shell(self, cols: int, rows: int):
        await self.connect()
        box = _box(self.t)
        home = box + _home(self.t)
        master, slave = os.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        user = self.t.username or "user"
        env = {"HOME": home, "USER": user, "LOGNAME": user, "TERM": "xterm-256color", "LANG": "C.UTF-8",
               "PATH": "/usr/local/bin:/usr/bin:/bin", "PS1": f"\\[\\e[1;32m\\]{user}@sim-{self.t.host}\\[\\e[0m\\]:\\[\\e[1;34m\\]\\w\\[\\e[0m\\]$ "}
        proc = await asyncio.create_subprocess_exec("/bin/bash", "--norc", "--noprofile", "-i", stdin=slave, stdout=slave, stderr=slave,
                                                    cwd=home, env=env, start_new_session=True, preexec_fn=_ctty)
        os.close(slave)
        return _Shell(master, proc)

    async def start_sftp_client(self):
        await self.connect()
        return SimSftp(_box(self.t), _home(self.t), self.t)

    async def close(self) -> None:
        return None


class _File:
    def __init__(self, fh):
        self.fh = fh

    async def read(self, n: int = -1) -> bytes:
        return await asyncio.to_thread(self.fh.read, n)

    async def write(self, data: bytes) -> int:
        return await asyncio.to_thread(self.fh.write, data)

    async def close(self) -> None:
        await asyncio.to_thread(self.fh.close)


class _Open:
    """Like asyncssh: `await cl.open(...)` and `async with cl.open(...) as f` both work."""

    def __init__(self, real: str, mode: str):
        self.real, self.mode, self.f = real, mode, None

    async def _do(self) -> _File:
        self.f = _File(await asyncio.to_thread(open, self.real, self.mode))
        return self.f

    def __await__(self):
        return self._do().__await__()

    async def __aenter__(self) -> _File:
        return await self._do()

    async def __aexit__(self, *exc) -> None:
        if self.f:
            await self.f.close()


class SimSftp:
    """The subset of asyncssh's SFTPClient that remote.py uses, over a sandbox folder (paths cannot leave it)."""

    def __init__(self, box: str, home: str, target: Optional[Target] = None):
        self.box, self.home, self.t = os.path.realpath(box), home, target

    def _real(self, p: str) -> str:
        if self.t is not None and not os.path.isdir(self.box + self.home):
            _ensure(self.t)                # the test kit wiped the server while this connection was pooled: rebuild it
        v = posixpath.normpath(p if p.startswith("/") else posixpath.join(self.home, p))
        real = os.path.realpath(self.box + ("" if v == "/" else v))
        if real != self.box and not real.startswith(self.box + os.sep):
            raise PermissionError(errno.EACCES, "Permission denied")
        return real

    @staticmethod
    def _attrs(st: os.stat_result) -> SimpleNamespace:
        return SimpleNamespace(permissions=st.st_mode, size=st.st_size, mtime=int(st.st_mtime))

    async def realpath(self, p: str) -> str:
        return self.home if p in (".", "", "~") else posixpath.normpath(p)

    async def readdir(self, p: str) -> List[SimpleNamespace]:
        real = self._real(p)
        out = []
        for name in await asyncio.to_thread(os.listdir, real):
            try:
                st = os.lstat(os.path.join(real, name))
            except OSError:
                continue
            out.append(SimpleNamespace(filename=name, attrs=self._attrs(st)))
        return out

    async def stat(self, p: str) -> SimpleNamespace:
        return self._attrs(await asyncio.to_thread(os.stat, self._real(p)))

    async def lstat(self, p: str) -> SimpleNamespace:
        return self._attrs(await asyncio.to_thread(os.lstat, self._real(p)))

    async def exists(self, p: str) -> bool:
        return os.path.exists(self._real(p))

    def open(self, p: str, mode: str = "rb") -> _Open:
        return _Open(self._real(p), mode)

    async def mkdir(self, p: str) -> None:
        await asyncio.to_thread(os.mkdir, self._real(p))

    async def rename(self, a: str, b: str) -> None:
        dst = self._real(b)
        if os.path.exists(dst):
            raise OSError(errno.EEXIST, "Failure: destination exists")
        await asyncio.to_thread(os.rename, self._real(a), dst)

    async def remove(self, p: str) -> None:
        await asyncio.to_thread(os.remove, self._real(p))

    async def rmdir(self, p: str) -> None:
        await asyncio.to_thread(os.rmdir, self._real(p))

    def exit(self) -> None:
        return None


def reset() -> None:
    """Remove every simulated server's files (test kit)."""
    shutil.rmtree(ROOT, ignore_errors=True)
