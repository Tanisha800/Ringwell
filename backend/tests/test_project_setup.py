"""Checks that the project is installed and that secrets stay out of git."""

import re
import subprocess
from pathlib import Path

import ringwell

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_package_is_installed():
    assert re.fullmatch(r"\d+\.\d+\.\d+", ringwell.__version__)


def test_env_example_contains_names_but_no_values():
    lines = (REPO_ROOT / ".env.example").read_text().splitlines()
    settings = [line for line in lines if line.strip() and not line.startswith("#")]

    assert settings, ".env.example should list at least one setting"
    # Report only the name, so a pasted key never reaches the test output.
    bad_names = [
        line.partition("=")[0] for line in settings if not re.fullmatch(r"[A-Z][A-Z0-9_]*=", line)
    ]
    assert not bad_names, f"Remove the values from .env.example for: {bad_names}"


def test_git_ignores_env_but_not_the_example():
    def is_ignored(name: str) -> bool:
        result = subprocess.run(
            ["git", "check-ignore", "--quiet", "--no-index", name], cwd=REPO_ROOT, check=False
        )
        assert result.returncode in (0, 1), "git check-ignore failed"
        return result.returncode == 0

    assert is_ignored(".env")
    assert is_ignored("backend/.env")
    assert not is_ignored(".env.example")
