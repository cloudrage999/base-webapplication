"""The linter finds real bugs (undefined / shadowed names). A shadowed module name inside startup() once made every backend
fail to start (UnboundLocalError), and no test noticed: this keeps ruff's 'real bugs only' rule set green."""
import shutil, subprocess, os, pytest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")


@pytest.mark.skipif(shutil.which("ruff") is None, reason="ruff not installed")
def test_ruff_real_bug_rules_are_clean():
    r = subprocess.run(["ruff", "check", "backend", "--output-format", "concise"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


