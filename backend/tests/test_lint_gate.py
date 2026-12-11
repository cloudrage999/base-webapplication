"""The linter finds real bugs (undefined / shadowed names). A shadowed module name inside startup() once made every backend
fail to start (UnboundLocalError), and no test noticed: this keeps ruff's 'real bugs only' rule set green."""
import shutil, subprocess, os, pytest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")


@pytest.mark.skipif(shutil.which("ruff") is None, reason="ruff not installed")
def test_ruff_real_bug_rules_are_clean():
    r = subprocess.run(["ruff", "check", "backend", "--output-format", "concise"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_scenarios_read_orders_from_the_data_redis():
    """Order records live in the DATA Redis. Since the redis-ctl split, scenarios were wired to the control instance, so Finish
    recording found no orders ('none were new orders'). Guard the wiring."""
    src = open(os.path.join(ROOT, "backend", "app", "main.py"), encoding="utf-8").read()
    i = src.index("_scn_wiring.setup(")
    assert "redis_fn=lambda: session_manager.redis" in src[i:i + 600]
