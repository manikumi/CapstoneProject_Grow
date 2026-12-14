"""Phase 0 exit check: no scraped content, databases or secrets are tracked by Git."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_no_forbidden_files_tracked():
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True)
    if out.returncode != 0:
        return  # not a git checkout
    for f in out.stdout.splitlines():
        assert not f.startswith("data/processed/"), f
        assert not f.startswith("data/reviews/"), f
        assert not f.endswith(".db"), f
        assert f != ".env", f
