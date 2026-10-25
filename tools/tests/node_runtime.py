"""One resolver for the Node.js executable the browser-module tests drive.

Every suite that spawns Node for the Mission Control and dashboard oracles obtains
the executable here: the runtime is discovered on the machine instead of being
pinned to one host's install path. ``RP_NODE`` names an explicit executable and
wins over discovery; otherwise the ``node`` on PATH is used. The candidate is
verified by asking it for its version, and a runtime that is missing, not
executable, unparseable or older than 18 is an explicit test failure with an
actionable message — never a skip (a skip would silently drop the coverage these
suites exist for) and never a substitute path.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess

import pytest

MINIMUM_MAJOR = 18
PROBE_TIMEOUT = 30  # seconds; a usable runtime answers --version far faster

_ACTION = (
    'Install Node.js and make "node" available on PATH, or set RP_NODE to the '
    "absolute path of a Node.js executable."
)

# One verdict per (RP_NODE, PATH) pair: a session that never retargets its runtime
# probes it exactly once, while a caller that points the resolver at a different
# runtime re-resolves instead of being answered with the earlier verdict.
_resolved: dict[tuple[str, str], str] = {}


def _refuse(found: str) -> None:
    pytest.fail(
        f"Node.js {MINIMUM_MAJOR} or newer is required for the Mission Control "
        f"browser-module tests, but {found}. {_ACTION}",
        pytrace=False,
    )


def _major_version(executable: str) -> int | None:
    """The major version the runtime reports, or None when it cannot be established."""
    try:
        probe = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if probe.returncode != 0:
        return None
    reported = re.search(r"v(\d+)", (probe.stdout or "") + (probe.stderr or ""))
    return int(reported.group(1)) if reported else None


def _resolve() -> str:
    override = os.environ.get("RP_NODE")
    if override:
        if not os.path.isfile(override) or not os.access(override, os.X_OK):
            _refuse(f'the RP_NODE override "{override}" is not an existing executable file')
        executable = override
    else:
        executable = shutil.which("node")
        if not executable:
            _refuse('"node" was not found on PATH')
    major = _major_version(executable)
    if major is None:
        _refuse(f'"{executable}" did not report a usable version from node --version')
    if major < MINIMUM_MAJOR:
        _refuse(f'"{executable}" reports version {major}, older than {MINIMUM_MAJOR}')
    return executable


def node_executable() -> str:
    """The verified Node.js executable the browser-module tests drive."""
    key = (os.environ.get("RP_NODE") or "", os.environ.get("PATH") or "")
    if key not in _resolved:
        _resolved[key] = _resolve()
    return _resolved[key]
