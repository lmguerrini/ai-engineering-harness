"""Unit controls for the shared Node.js runtime resolver.

The resolver decides how every Node-driven suite obtains its executable, so its
own behaviour is pinned here against synthetic runtimes: small version-printing
executables created under ``tmp_path`` stand in for real installs, and ``RP_NODE``
/ ``PATH`` are retargeted with ``monkeypatch``. No control depends on the real
machine's Node — a machine without Node passes this module while the driven
suites fail honestly with the resolver's diagnostic.
"""

from __future__ import annotations

import pathlib

import pytest

import node_runtime

DIAGNOSTIC = (
    "Node.js 18 or newer is required for the Mission Control browser-module tests"
)
GUIDANCE = 'make "node" available on PATH, or set RP_NODE'


def fake_node(directory: pathlib.Path, name: str, version: str) -> str:
    """A synthetic runtime: an executable script whose --version prints v<version>."""
    path = directory / name
    path.write_text(f'#!/bin/sh\necho "v{version}"\n', encoding="utf-8")
    path.chmod(0o755)
    return str(path)


@pytest.fixture(autouse=True)
def no_inherited_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """No control here may inherit the host's own runtime choice."""
    monkeypatch.delenv("RP_NODE", raising=False)


def require_diagnostic_failure() -> str:
    """The resolver must fail (never skip) and name the actionable way out."""
    with pytest.raises(BaseException) as caught:
        node_runtime.node_executable()
    assert caught.type is pytest.fail.Exception, caught.type
    assert not isinstance(caught.value, pytest.skip.Exception)
    message = str(caught.value)
    assert DIAGNOSTIC in message, message
    assert GUIDANCE in message, message
    return message


def test_override_wins_over_path_discovery(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """RP_NODE names the runtime to drive; a different one on PATH never replaces it."""
    override = fake_node(tmp_path, "chosen-runtime", "18.19.1")
    monkeypatch.setenv("RP_NODE", override)
    monkeypatch.setenv("PATH", str(tmp_path))
    on_path = fake_node(tmp_path, "node", "24.0.0")
    assert override != on_path
    assert node_runtime.node_executable() == override


@pytest.mark.parametrize(
    "override",
    [
        pytest.param("missing", id="missing-file"),
        pytest.param("inert", id="not-executable"),
        pytest.param("directory", id="directory"),
    ],
)
def test_unusable_override_fails_even_when_path_holds_a_runtime(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, override: str
) -> None:
    """An override that is not an existing executable file is refused, not rescued."""
    monkeypatch.setenv("PATH", str(tmp_path))
    fake_node(tmp_path, "node", "24.0.0")  # a healthy runtime PATH could offer
    if override == "missing":
        chosen = str(tmp_path / "absent-runtime")
    elif override == "inert":
        inert = tmp_path / "inert-runtime"
        inert.write_text('#!/bin/sh\necho "v24.0.0"\n', encoding="utf-8")
        inert.chmod(0o644)
        chosen = str(inert)
    else:
        chosen = str(tmp_path)
    monkeypatch.setenv("RP_NODE", chosen)
    assert chosen in require_diagnostic_failure()


def test_no_node_on_path_fails(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With no runtime to drive the suites through, the run must stop and say why."""
    monkeypatch.setenv("PATH", str(tmp_path))
    assert '"node" was not found on PATH' in require_diagnostic_failure()


def test_too_old_runtime_is_refused(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A runtime below the required major is unusable, whatever its patch level."""
    monkeypatch.setenv("RP_NODE", fake_node(tmp_path, "old-runtime", "16.20.2"))
    assert "16" in require_diagnostic_failure()


def test_unparseable_version_output_is_refused(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A runtime that cannot state its version cannot be trusted to run the oracles."""
    runtime = tmp_path / "mute-runtime"
    runtime.write_text('#!/bin/sh\necho "not a version"\n', encoding="utf-8")
    runtime.chmod(0o755)
    monkeypatch.setenv("RP_NODE", str(runtime))
    require_diagnostic_failure()


@pytest.mark.parametrize("version", ["18.20.4", "24.10.0"])
def test_required_and_current_versions_resolve_their_executable(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    """The oldest supported major and a current one both resolve to the named runtime."""
    runtime = fake_node(tmp_path, f"runtime-{version}", version)
    monkeypatch.setenv("RP_NODE", runtime)
    assert node_runtime.node_executable() == runtime


def test_discovery_resolves_the_node_on_path(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without an override, the node on PATH is verified and used as found."""
    runtime = fake_node(tmp_path, "node", "20.18.1")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert node_runtime.node_executable() == runtime


def test_a_missing_runtime_is_a_failure_not_a_skip(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing coverage must surface as a failure; a skip would hide it."""
    monkeypatch.setenv("PATH", str(tmp_path))  # no node here
    with pytest.raises(BaseException) as caught:
        node_runtime.node_executable()
    assert caught.type is pytest.fail.Exception, caught.type
    assert not isinstance(caught.value, pytest.skip.Exception)
