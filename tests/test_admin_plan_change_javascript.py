"""Run the real admin template methods with fetch doubles, without a browser."""

from pathlib import Path
from shutil import which
from subprocess import run


def test_admin_plan_change_template_behavior() -> None:
    node = which("node")
    assert node is not None, "Node.js is required for admin template behavior tests"
    root = Path(__file__).resolve().parents[1]
    result = run(
        [node, "--test", "tests/javascript/admin_plan_change.cjs"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
