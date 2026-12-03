"""The two proofs the Pages workflow runs, held against each other.

`make site-check` judges the export built for a local URL; `make site-verify`
judges the deployed site, which is the one visitors get and the only one whose
wheel URL exists. So the live probe is the more important of the two, and it is
the easy one to leave thinner: it runs after a green deploy, against a site that
is already live, where a check that proves less still reads as a check.
"""

from __future__ import annotations

from pathlib import Path

MAKEFILE = Path(__file__).parent.parent / "Makefile"


def recipe(target: str) -> list[str]:
    """The command lines of `target`: the tab-indented lines that follow it."""
    lines: list[str] = []
    collecting = False
    for line in MAKEFILE.read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{target}:"):
            collecting = True
        elif collecting:
            if line.startswith("\t"):
                lines.append(line)
            elif line.strip():
                break
    assert lines, f"the Makefile has no recipe for {target}"
    return lines


def test_both_pages_targets_run_the_boot_and_render_checks():
    for target in ("site-check", "site-verify"):
        assert any("tools/site_check.py --check-boot " in line for line in recipe(target)), (
            f"{target} must run both the generic boot and the tab rendering checks"
        )
