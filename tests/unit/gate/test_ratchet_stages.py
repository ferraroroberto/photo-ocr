"""Gate wiring for the scaffold ratchets added after the conventions stage.

Every row of STAGES is one vendored ratchet. Per row, three facts are pinned: the
script exits 3 (NOT CONFIRMED) when part of the tree cannot be read, the pre-ship
gate maps 3 to its own failure and runs the stage ahead of the e2e routing block,
and the ratchet is declared in `.fleet.toml` with its script vendored. Throwaway git
repos in a temp directory: nothing real is rewritten.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tomllib
from pathlib import Path

import fleet_ratchets
import pytest
from fleet_ratchets.ratchet_baseline import TIER_ENV, WEEKLY_TIER

from src.no_window import NO_WINDOW

_RATCHETS = __import__("pathlib").Path(fleet_ratchets.__path__[0])

REPO_ROOT = Path(__file__).resolve().parents[3]
GATE_PS1 = REPO_ROOT / "scripts" / "verify-before-ship.ps1"

# name -> (exit variable in the gate, repo files that make the script exit 3)
STAGES: dict[str, tuple[str, dict[str, bytes]]] = {
    "comment": ("$commentExit", {"broken.py": b"def f(:\n"}),
    "instruction": ("$instructionExit", {"CLAUDE.md": b"\xff\xfe not utf-8\n"}),
    "doc_refs": ("$docRefsExit", {"README.md": b"\xff\xfe not utf-8\n"}),
    "dead_code": ("$deadCodeExit", {"broken.py": b"def f(:\n"}),
    "windows_only": ("$windowsOnlyExit", {"tests/test_broken.py": b"def f(:\n"}),
    "probe_fake": ("$probeFakeExit", {"tests/test_broken.py": b"def f(:\n"}),
    "usage_track": ("$usageTrackExit", {"app/webapp/static/broken.js": b"const s = 'never closed;\n"}),
    # The map must exist and parse before the code is read, so a bare one rides along.
    "ux_surface": ("$uxSurfaceExit", {
        "app/webapp/static/broken.js": b"const s = 'never closed;\n",
        "docs/ux-surfaces.yaml": b"app: t\nareas:\n  - id: a\n    title: A\nsurfaces: []\n",
    }),
}

# Rules a table must name to be valid at all; the other ratchets run on `enabled` alone.
TABLE_EXTRA = {
    "usage_track": 'rules = ["untracked-control"]\n',
    "probe_fake": 'probes = ["src/*.py"]\n',
}

# Where a ratchet reads an empty baseline from, when it is not the entries file at the root.
BASELINES = {"probe_fake": (".ratchets/probe-fake.json", b'{"version": 1, "hits": []}\n')}


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True,
        stdin=subprocess.DEVNULL, creationflags=NO_WINDOW,
    )


@pytest.mark.parametrize("name", STAGES)
def test_an_unreadable_tree_exits_three_not_a_pass(name: str, tmp_path: Path) -> None:
    baseline_rel, baseline = BASELINES.get(
        name, (f".{name.replace('_', '-')}-ratchet-baseline.json", b'{"version": 1, "entries": []}\n')
    )
    files = {
        ".fleet.toml": f"[{name}_ratchet]\nenabled = true\n{TABLE_EXTRA.get(name, '')}".encode(),
        baseline_rel: baseline,
        **STAGES[name][1],
    }
    for rel, data in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(data)
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    # A weekly check prints WEEKLY and exits 0 on a per-change run, so only the
    # weekly tier gives a verdict to assert on.
    proc = subprocess.run(
        [sys.executable, str(_RATCHETS / f"{name}_ratchet.py"), "--root", str(tmp_path)],
        capture_output=True, text=True, stdin=subprocess.DEVNULL,
        creationflags=NO_WINDOW, check=False, env={**os.environ, TIER_ENV: WEEKLY_TIER},
    )
    assert proc.returncode == 3
    assert next(iter(STAGES[name][1])) in proc.stdout + proc.stderr


@pytest.mark.parametrize("name", STAGES)
def test_the_gate_runs_the_stage_unrouted_and_fails_closed_on_three(name: str) -> None:
    text = GATE_PS1.read_text(encoding="utf-8")
    lines = text.splitlines()
    var = STAGES[name][0]
    run = [ln for ln in lines if f"fleet_ratchets.{name}_ratchet" in ln and ln.lstrip().startswith("&")]
    assert len(run) == 1
    three = [ln for ln in lines if f"{var} -eq 3" in ln]
    assert len(three) == 1 and "NOT CONFIRMED" in three[0] and "Fail" in three[0]
    assert any(f"{var} -ne 0" in ln and "Fail" in ln for ln in lines)
    # Ahead of the e2e routing block, so a diff routed to tier `skip` still runs it:
    # a whole-tree count cannot be narrowed by the diff.
    assert text.index(f"fleet_ratchets.{name}_ratchet") < text.index('$tier = "full"')


@pytest.mark.parametrize("name", STAGES)
def test_the_ratchet_is_declared(name: str) -> None:
    fleet = tomllib.loads((REPO_ROOT / ".fleet.toml").read_text(encoding="utf-8"))
    table = fleet[f"{name}_ratchet"]
    assert table["enabled"] is True
    assert (REPO_ROOT / table["baseline"]).is_file()
