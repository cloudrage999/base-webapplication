"""Starts a throw-away Redis on 127.0.0.1:6390 when none is listening (several test modules need a real Redis: Lua scripts,
pipelines). Stopped again at the end of the session if we started it. Set TEST_REDIS_URL to use your own."""
import atexit, os, shutil, socket, subprocess, time

_proc = None


def _up(port=6390) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), 0.3).close()
        return True
    except OSError:
        return False


def pytest_configure(config):
    global _proc
    if os.environ.get("TEST_REDIS_URL") or _up() or not shutil.which("redis-server"):
        return
    _proc = subprocess.Popen(["redis-server", "--port", "6390", "--save", "", "--appendonly", "no"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        if _up():
            break
        time.sleep(0.1)
    atexit.register(lambda: _proc and _proc.terminate())

