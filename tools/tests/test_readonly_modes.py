"""The read-only-mode oracle: a governance helper must not write on a read.

The founder requirement this proves, concretely: a governance helper's `--help`
fell through and rewrote a record. For every tool
this release touches or adds, three invocations are proved against a fixture
governance directory, and after each of them the fixture must come back
byte-identical — same files, same bytes, nothing new:

  * `--help`, which must exit 0 and print a usage;
  * one unrecognised flag, which must be refused (non-zero, no traceback)
    without touching anything either;
  * the default read path — the tool's ordinary report, invoked with the
    fixture paths and no mode flag at all. A report that finds problems may
    exit non-zero; finding problems is still a read. What it may not do is
    write, create, or raise.

A fourth case is added for a tool only where its own `--help` text names one
of the convenience modes outright, since a mode that exists is a mode that
can be run. Nothing here asserts the exit status of a default read: a
refusal, a `NOT_ROUTABLE` disposition and a clean report are all reads, and
only a write or a raise is the hazard.

A touched module with no `__main__` block has no CLI and is given no cases;
the excluded set is asserted to be exactly `project_contract.py`, so a new
exclusion is a visible test change rather than a silent hole.

The oracle is proven discriminating by two negative controls: tiny helpers,
written into `tmp_path` and not part of the toolbelt, one of which rewrites a
file on `--help` and one of which creates a new one. The same snapshot check
must catch both, or every passing case above would be equally consistent
with an oracle that never looks.

Qualification (added with the expanded cases at the end of this file): "proved"
above means "no write observed by the snapshot or the audit runner" and nothing
stronger. The snapshot sees final bytes of the fixture root only; the audit
runner sees Python-level effects of the tool's own process; a child process is
seen only through the snapshot and its recorded argv. One observed exception is
allowlisted: the Mission Control `--git-config` case makes temporary scopes
under the declared temporary root (see `AUDIT_CASE_ALLOWLIST`).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = ROOT / "tools"
TEMPLATES_DIR = ROOT / "templates"

UNRECOGNISED_FLAG = "--no-such-flag-9f"

#: The pseudo-mode that means "no mode flag at all": the tool's ordinary
#: report over the fixture paths, which is the read a coordinator actually
#: runs and the one the read-only-mode hazard was about.
DEFAULT_READ = "default-read"

#: Convenience modes probed only where a tool's own `--help` text names them
#: literally — this release's tools mostly do not carry any of these, and
#: that absence is discovered here rather than assumed.
CANDIDATE_MODES = ("--version", "--check", "--status", "--dry-run")

#: This release's touched set for read-only modes, deliberately not the whole
#: toolbelt: the founder bounded it to what 2.6.0 adds or changes, and a
#: repository-wide sweep would test tools nobody asked this release about.
#: Each is listed only if it has a `__main__` block, i.e. is a CLI at all —
#: that criterion is applied (and the exclusions asserted) below, so the
#: comment is the intent and `TOOLS_WITHOUT_A_CLI` is the enforcement.
TOUCHED_TOOLS = (
    "provider_manifest.py",
    "routing.py",
    "resource_observation.py",
    "capacity.py",
    "continuation.py",
    "adapter_pin.py",
    "qualification.py",
    "projection.py",
    "console.py",
    "capacity_record.py",
    "workspace_report.py",
    "backend_contract.py",
    "project_contract.py",
    "gitread.py",
)

#: A `__main__` block, whatever the author's spacing or quote style. A
#: substring test for one canonical spelling would silently exclude a real
#: CLI whose author wrote it differently — which is a hole, not a filter.
_MAIN_BLOCK = re.compile(r"""if\s+__name__\s*==\s*(['"])__main__\1\s*:""")

#: Every touched module with no CLI at all. Running such a module as a script
#: executes nothing and exits 0 on any argument, so no assertion here could
#: mean anything for it — but which modules that is must be pinned, not
#: discovered silently by whoever adds one next.
TOOLS_WITHOUT_A_CLI = tuple(
    tool
    for tool in TOUCHED_TOOLS
    if not _MAIN_BLOCK.search((TOOLS_DIR / tool).read_text(encoding="utf-8"))
)

#: The arguments each tool needs beside a mode flag: the fixture files its
#: ordinary path reads, plus any flag its own parser makes mandatory. The
#: same table serves the unrecognised-flag case (argparse answers the flag
#: last) and the default read, so the invocation exercised is the invocation
#: a coordinator would type.
#:
#: `capacity.py` reads no fixture file — its ordinary path is a pure function
#: of its required flags and a task name, none of which a governance
#: directory can supply — so its arguments are spelled out here and it is the
#: snapshot assertion that carries the whole weight for it.
FIXTURE_ARGV = {
    "provider_manifest.py": ("providers/manifest.json",),
    "routing.py": ("observations.jsonl",),
    "resource_observation.py": (),
    "capacity.py": ("--pool", "p", "--authority", "authority_free",
                    "--executor", "e", "task-under-capacity"),
    "continuation.py": ("CONTINUATION.json",),
    "adapter_pin.py": ("--project", "PROJECT.yaml"),
    "qualification.py": ("observations.jsonl",),
    "projection.py": (".",),
    "console.py": (".",),
    "capacity_record.py": ("check", "CAPACITY.json"),
    "workspace_report.py": ("repo",),
    "backend_contract.py": ("observations.jsonl",),
    "gitread.py": ("repo", "whitespace-damage"),
}

#: `resource_observation.py` reads a status-line payload from stdin; every
#: invocation supplies an empty one so it never blocks waiting for input.
#: Its default read is that empty payload, so its `FIXTURE_ARGV` is empty for
#: the same reason, not by omission.
STDIN_TEXT = {"resource_observation.py": ""}

_FLAG_TOKEN = re.compile(r"(?<![\w-])(--[a-z][a-z-]*)(?![\w-])")


def _flags_mentioned(text: str) -> set[str]:
    """The exact flag spellings a help text names, as whole tokens.

    A substring search would let `--status-line` answer for `--status`,
    which is a different flag with a different contract. Word-bounded so a
    mode is only exercised where the tool actually declares it.
    """
    return set(_FLAG_TOKEN.findall(text))


def _argv_for(tool: str, mode: str) -> tuple[str, ...]:
    if mode == "--help":
        return ("--help",)
    if mode == DEFAULT_READ:
        return FIXTURE_ARGV.get(tool, ())
    return (*FIXTURE_ARGV.get(tool, ()), mode)


def _invoke(tool: str, argv: tuple[str, ...], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOLS_DIR / tool), *argv],
        cwd=str(cwd), capture_output=True, text=True, timeout=60,
        input=STDIN_TEXT.get(tool),
    )


def _discover_cases() -> list[tuple[str, str]]:
    """(tool, mode) pairs: `--help`, the unrecognised flag and the default
    read for every touched CLI, plus a candidate mode only where that tool's
    own `--help` names it.

    The invocation needs a working directory before any fixture exists, and
    it cannot be `tmp_path`: cases are discovered at import time, when
    collection has not yet built a single fixture. So this uses a
    `TemporaryDirectory` of its own — cleaned up by the context manager, and
    never a fixture directory, because nothing here asserts on it.
    """
    cases: list[tuple[str, str]] = []
    with tempfile.TemporaryDirectory(prefix="readonly-mode-discovery-") as scratch:
        for tool in TOUCHED_TOOLS:
            if tool in TOOLS_WITHOUT_A_CLI:
                continue
            help_result = _invoke(tool, ("--help",), Path(scratch))
            cases.append((tool, "--help"))
            cases.append((tool, UNRECOGNISED_FLAG))
            cases.append((tool, DEFAULT_READ))
            mentioned = _flags_mentioned(help_result.stdout + help_result.stderr)
            for mode in CANDIDATE_MODES:
                if mode in mentioned:
                    cases.append((tool, mode))
    return cases


READONLY_MODE_CASES = _discover_cases()


@pytest.fixture
def fixture_dir(tmp_path):
    return _build_fixture(tmp_path / "fixture")


#: A child environment that inherits nothing: the fixture's history must not
#: depend on whoever runs the suite. A global `commit.gpgsign=true` would
#: fail the commit outright, and an `init.templateDir` pointing elsewhere
#: would shape `.git` — so every channel a user configuration could reach git
#: through is closed here, and the identity is fixed so the commit object's
#: bytes are the same on every machine.
#:
#: `PATH` is the one variable inherited, because the rest of the suite already
#: trusts the git it resolves; pinning system locations instead would make the
#: fixture fail on a machine whose git lives elsewhere, and a path literal is
#: also what the outgoing scan refuses to let leave.
FIXTURE_GIT_ENV = {
    "PATH": os.environ.get("PATH", ""),
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_AUTHOR_NAME": "fixture",
    "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
    "GIT_COMMITTER_NAME": "fixture",
    "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
}


def _run_git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ("git", *args), cwd=str(cwd), capture_output=True, text=True, check=True,
        timeout=30, env=FIXTURE_GIT_ENV,
    )


def _build_fixture(root: Path) -> Path:
    """A minimal governance directory: a subject repository, a project
    contract, a continuation record, a capacity record, an observation log
    and a provider manifest — one of each file shape a touched tool reads."""
    root.mkdir(parents=True)

    repo = root / "repo"
    repo.mkdir()
    _run_git(repo, "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main", "init", "-q")
    (repo / "f.txt").write_text("hello\n", encoding="utf-8")
    _run_git(repo, "add", "f.txt")
    _run_git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "init")

    (root / "PROJECT.yaml").write_text(
        "project:\n  name: fixture-project\n  repo_path: repo\n"
        "adapters: []\n"
        "routing:\n  observations: observations.jsonl\n"
        "pack:\n  root_path: placeholder\n  version_adopted: placeholder\n",
        encoding="utf-8",
    )

    template = TEMPLATES_DIR / "CONTINUATION.json.template"
    try:
        continuation_text = template.read_text(encoding="utf-8")
        json.loads(continuation_text)
    except (OSError, json.JSONDecodeError):
        continuation_text = json.dumps({
            "capability": "x", "updated_at": "", "actionable": [], "waits": [],
            "blockers": [], "budgets": {}, "evidence": {},
        })
    (root / "CONTINUATION.json").write_text(continuation_text, encoding="utf-8")

    (root / "CAPACITY.json").write_text(json.dumps({"pools": []}), encoding="utf-8")
    # An outcome the derivation recognises, so the tools that read this log
    # get as far as their report instead of stopping at a well-earned refusal
    # about a malformed record — a refusal never reaches the code the oracle
    # is trying to watch.
    (root / "observations.jsonl").write_text(
        json.dumps({"task_class": "x", "configuration": "y", "outcome": "validated"}) + "\n",
        encoding="utf-8",
    )

    providers = root / "providers"
    providers.mkdir()
    shutil.copyfile(TEMPLATES_DIR / "providers" / "moonshot-kimi-code.dormant.json", providers / "manifest.json")

    return root


def _snapshot(root: Path) -> dict[str, str]:
    """Relative path -> sha256 of bytes, for every file under root. Mtime is
    deliberately not part of this: only bytes and names are the property."""
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _differences(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """Paths that appeared, vanished or changed bytes between two snapshots."""
    return sorted(path for path in set(before) | set(after) if before.get(path) != after.get(path))


@pytest.mark.parametrize(
    "tool, mode", READONLY_MODE_CASES,
    ids=[f"{tool}:{mode}" for tool, mode in READONLY_MODE_CASES],
)
def test_a_touched_tools_read_only_mode_leaves_the_fixture_untouched(tool, mode, fixture_dir):
    before = _snapshot(fixture_dir)
    result = _invoke(tool, _argv_for(tool, mode), fixture_dir)
    after = _snapshot(fixture_dir)

    changed = _differences(before, after)
    assert not changed, f"{tool} {mode} left the fixture different at: {changed}"
    new_paths = sorted(set(after) - set(before))
    assert not any(path.endswith((".tmp", ".lock", ".bak")) for path in new_paths), (
        f"{tool} {mode} created residue: {new_paths}"
    )

    if mode == "--help":
        # Help is answered either by argparse (exit 0, usage on stdout) or, for
        # a positional-only CLI, by a usage refusal (usage on stderr, non-zero):
        # both are stated answers. A traceback or silence is neither.
        assert "Traceback" not in result.stderr, f"{tool} --help raised instead of answering:\n{result.stderr}"
        assert "usage" in (result.stdout + result.stderr).lower(), (
            f"{tool} --help printed no usage (exit {result.returncode})"
        )
    if mode == UNRECOGNISED_FLAG:
        assert result.returncode != 0, f"{tool} accepted {UNRECOGNISED_FLAG} as if it were valid"
        assert "Traceback" not in result.stderr, f"{tool} {mode} raised instead of refusing:\n{result.stderr}"
    if mode == DEFAULT_READ:
        # The ordinary read may refuse (exit non-zero) — a report that finds
        # problems is still a read. It may not raise: a traceback is the tool
        # losing, not answering, and a traceback on stdout of a status-line
        # helper is exactly the read-only-mode hazard in another costume.
        assert "Traceback" not in result.stderr, (
            f"{tool} raised on its default read instead of reporting:\n{result.stderr}"
        )


def test_the_touched_modules_without_a_cli_are_exactly_the_expected_set():
    """Which touched modules get no cases must be pinned, not emergent. A
    module that loses its `__main__` block — or a new touched module written
    without one — drops out of the oracle above silently unless this list is
    a visible test change."""
    assert TOOLS_WITHOUT_A_CLI == ("project_contract.py",)


_MUTATING_HELPER = """\
import sys
from pathlib import Path

if "--help" in sys.argv[1:]:
    Path(sys.argv[1]).write_text("rewritten by the negative control\\n", encoding="utf-8")
    print("usage: mutating-helper TARGET [--help]")
    raise SystemExit(0)
print("nothing to do")
"""


def test_the_snapshot_check_detects_a_control_helper_that_rewrites_on_help(tmp_path):
    """The read-only-mode hazard, reproduced on purpose: a helper that mutates a file
    the moment it is asked for `--help`. If the snapshot check missed this,
    every passing case above would be equally consistent with an oracle that
    never looks — so the check must catch this one to mean anything."""
    fixture = _build_fixture(tmp_path / "control-fixture")
    helper = tmp_path / "mutating_helper.py"
    helper.write_text(_MUTATING_HELPER, encoding="utf-8")
    target = fixture / "observations.jsonl"

    before = _snapshot(fixture)
    result = subprocess.run(
        [sys.executable, str(helper), str(target), "--help"],
        cwd=str(fixture), capture_output=True, text=True, timeout=60,
    )
    after = _snapshot(fixture)

    assert result.returncode == 0
    changed = _differences(before, after)
    assert changed, "the control helper's rewrite must be visible as a difference"


_CREATING_HELPER = """\
import sys
from pathlib import Path

if "--help" in sys.argv[1:]:
    Path(sys.argv[1]).write_text("created by the negative control\\n", encoding="utf-8")
    print("usage: creating-helper TARGET [--help]")
    raise SystemExit(0)
print("nothing to do")
"""


def test_the_snapshot_check_detects_a_control_helper_that_creates_on_help(tmp_path):
    """The other half of the property: `--help` must not leave anything new
    behind either. A helper that only rewrites existing files exercises the
    changed-bytes half of the snapshot; this one creates a file that was
    never there, which only the appeared-paths half can see."""
    fixture = _build_fixture(tmp_path / "control-fixture")
    helper = tmp_path / "creating_helper.py"
    helper.write_text(_CREATING_HELPER, encoding="utf-8")
    created = fixture / "created-by-help.json"

    before = _snapshot(fixture)
    result = subprocess.run(
        [sys.executable, str(helper), str(created), "--help"],
        cwd=str(fixture), capture_output=True, text=True, timeout=60,
    )
    after = _snapshot(fixture)

    assert result.returncode == 0
    changed = _differences(before, after)
    assert changed, "the control helper's creation must be visible as a difference"
    assert "created-by-help.json" in changed, (
        f"the control helper's new file must be the difference, not side noise: {changed}"
    )


# =============================================================================
# Expanded read-only modes: the deferred surfaces and every read mode of every
# tool this release changed.
#
# What each instrument here observes, and the only claim made from it:
#
#   * the before/after snapshot observes the final byte identity of the fixture
#     root. It cannot see a file created and removed again, nor a write outside
#     the root;
#   * the audit runner observes Python-level effects in the tool's own process
#     at any path. A child process (git, for instance) is observed only through
#     the final snapshot and through its recorded argv; what a child creates and
#     removes, or writes outside the root, is not observed. The hermetic git
#     environment narrows that gap, it does not close it.
#
# So the claim is "no write observed by the snapshot or the audit runner" and
# never more than that. The one exception is the Mission Control `--git-config`
# case (MC-2), and its claim is this: the tool is observed to write only inside
# the declared temporary root, which it leaves empty, and to append to the declared
# ledger; the fixture is unchanged. For that case the test gives the tool a
# test-private root and ledger, and the allowance is containment on the path the
# audit runner resolved at event time. The limits of that instrument, one each:
# the result is specific to this test's isolated, initially empty declared root and
# says nothing about a populated or shared root; an audit event is recorded before
# the call, so a race between the resolution and the call is not excluded; child
# processes are observed only through the snapshot and their recorded argv; and the
# ledger check starts from an empty or absent ledger.
#
# Everything below is static tables and fixtures built under `tmp_path`: no new
# import-time subprocess, no new temporary directory, no machine path, no
# network and no socket. The audit runner's socket events are simulated.
# =============================================================================

import time  # noqa: E402
from typing import NamedTuple  # noqa: E402


class _Mode(NamedTuple):
    """One read mode: an id, the argv that selects it (relative to the fixture
    root, with `{HEAD}` and `{ARTIFACT_ID}` filled in at run time), the exit
    statuses the mode is pinned to, and where it reads."""

    id: str
    argv: tuple
    exits: tuple
    scope: str = "fixture"


#: "fixture" modes read only files inside the snapshotted root. An "audit-only"
#: mode reads the pack's own `policy/observations.jsonl`, which is outside the
#: root, so the fixture snapshot says nothing about it: it is judged by the audit
#: runner (no write event at any path) and by the digest of that file.
SCOPE_FIXTURE = "fixture"
SCOPE_AUDIT_ONLY = "audit-only"

_NOW = "1000"

#: The eligibility report's common spelling; each eligibility mode below adds
#: exactly the option it is about.
_ELIGIBILITY = ("--eligibility", "--observations", "observations.jsonl",
                "--task-class", "x", "--now", _NOW)

_ONCE = ("--registry", "registry.json", "--once")

_REGISTRY_FLAGS = ("--registry", "artifact-registry", "--hitl-ledger", "artifact-registry-ledger.jsonl")

#: The pinned changed-tool matrix: tool -> modes. A mode is an argv shape that
#: selects a distinct read path or output form; value options that only
#: parameterise one path are grouped into one modifier case so that every
#: advertised flag is exercised at least once. This is a NEW structure beside
#: `TOUCHED_TOOLS`/`FIXTURE_ARGV`, which stay as the earlier release pinned them.
CHANGED_TOOL_READ_MODES = {
    "routing.py": (
        _Mode("RT-H", ("--help",), (0,)),
        _Mode("RT-X", (UNRECOGNISED_FLAG,), (2,)),
        _Mode("RT-1", ("observations.jsonl",), (0,)),
        _Mode("RT-2", ("observations.jsonl", "--json"), (0,)),
        _Mode("RT-3", ("observations.jsonl", "--task-class", "x"), (0,)),
        _Mode("RT-4", ("observations.jsonl", "--discovery", "discovery.json"), (0,)),
        _Mode("RT-5", ("observations.jsonl", "--runtime-states", "runtime-states.json",
                       "--now", _NOW), (0,)),
        _Mode("RT-6", _ELIGIBILITY, (0,)),
        _Mode("RT-7", (*_ELIGIBILITY, "--json"), (0,)),
        _Mode("RT-8", (*_ELIGIBILITY, "--manifest", "providers/manifest.json",
                       "--authorised-pool", "P"), (0,)),
        _Mode("RT-9", (*_ELIGIBILITY, "--capacity", "CAPACITY.json"), (0,)),
        _Mode("RT-10", (*_ELIGIBILITY, "--project", "PROJECT-routing.yaml"), (0,)),
        _Mode("RT-11", (*_ELIGIBILITY, "--runtime-states", "runtime-states.json"), (0,)),
        _Mode("RT-12", (*_ELIGIBILITY, "--purpose", "PROBE", "--require-distinct-vendor",
                        "--subject-producer", "X", "--subject-vendor", "V"), (0,)),
        _Mode("RT-13", (*_ELIGIBILITY, "--environment-from-current-process"), (0,)),
        _Mode("RT-14", ("observations.jsonl", "--project", "PROJECT.yaml"), (2,)),
        _Mode("RT-15", ("--eligibility", "--observations", "observations.jsonl"), (2,)),
        _Mode("RT-0", (), (0,), SCOPE_AUDIT_ONLY),
    ),
    "continuation.py": (
        _Mode("CT-H", ("--help",), (0,)),
        _Mode("CT-X", (UNRECOGNISED_FLAG,), (2,)),
        _Mode("CT-1", ("CONTINUATION.json",), (0,)),
        _Mode("CT-2", ("CONTINUATION.json", "--relative-to", "."), (0,)),
    ),
    "projection.py": (
        _Mode("PJ-H", ("--help",), (0,)),
        _Mode("PJ-X", (UNRECOGNISED_FLAG,), (2,)),
        _Mode("PJ-1", (".",), (1,)),
        _Mode("PJ-2", (".", "--html"), (1,)),
        _Mode("PJ-3", (".", "--html", "--title", "T", "--theme", "futuristic",
                       "--accent", "#000000"), (1,)),
        _Mode("PJ-4", (".", "--contract", "PROJECT.yaml", "--continuation", "CONTINUATION.json",
                       "--capacity", "CAPACITY.json"), (1,)),
    ),
    "qualification.py": (
        _Mode("QF-H", ("--help",), (0,)),
        _Mode("QF-X", (UNRECOGNISED_FLAG,), (2,)),
        _Mode("QF-1", ("observations.jsonl",), (0,)),
        _Mode("QF-0", (), (0,), SCOPE_AUDIT_ONLY),
    ),
    "backend_contract.py": (
        _Mode("BC-H", ("--help",), (0,)),
        _Mode("BC-X", (UNRECOGNISED_FLAG,), (2,)),
        _Mode("BC-1", ("observations.jsonl",), (0,)),
        _Mode("BC-0", (), (0,), SCOPE_AUDIT_ONLY),
    ),
    "capability_open.py": (
        _Mode("CO-H", ("--help",), (0,)),
        _Mode("CO-X", (UNRECOGNISED_FLAG,), (2,)),
        _Mode("CO-1", ("PROJECT.yaml", "--home", "home"), (1,)),
        _Mode("CO-2", ("PROJECT.yaml", "--home", "home", "--json"), (1,)),
        _Mode("CO-3", (".", "--home", "home"), (1,)),
        _Mode("CO-4", ("PROJECT.yaml", "--home", "home", "--capability", "C",
                       "--change-class", "ROUTINE", "--design", "design.md",
                       "--mutation-begins-at", "{HEAD}"), (1,)),
        _Mode("CO-5", ("PROJECT.yaml", "--home", "home", "--release-index",
                       "release-index.json"), (1,)),
    ),
    "live_dashboard.py": (
        _Mode("LD-H", ("--help",), (0,)),
        _Mode("LD-X", (UNRECOGNISED_FLAG,), (2,)),
        _Mode("LD-1", _ONCE, (0,)),
        _Mode("LD-2", (*_ONCE, "--stale-after", "60", "--derive-floor", "0",
                       "--interval", "1", "--html", "page.html"), (0,)),
    ),
}

#: The matrix ids, typed a second time on purpose: the matrix above and this
#: list are two hand-written statements of the same inventory, and the test
#: fails if they disagree, so a row cannot be dropped or added silently.
CHANGED_TOOL_MODE_IDS = (
    "RT-H", "RT-X", "RT-1", "RT-2", "RT-3", "RT-4", "RT-5", "RT-6", "RT-7", "RT-8",
    "RT-9", "RT-10", "RT-11", "RT-12", "RT-13", "RT-14", "RT-15", "RT-0",
    "CT-H", "CT-X", "CT-1", "CT-2",
    "PJ-H", "PJ-X", "PJ-1", "PJ-2", "PJ-3", "PJ-4",
    "QF-H", "QF-X", "QF-1", "QF-0",
    "BC-H", "BC-X", "BC-1", "BC-0",
    "CO-H", "CO-X", "CO-1", "CO-2", "CO-3", "CO-4", "CO-5",
    "LD-H", "LD-X", "LD-1", "LD-2",
)

#: A changed tool that is a library only. Pinned separately from
#: `TOOLS_WITHOUT_A_CLI`, which keeps the earlier release's answer.
CHANGED_TOOLS_WITHOUT_A_CLI = ("activity.py",)

#: A flag a changed tool's `--help` names and no matrix argv uses, with the
#: reason. An entry with no reason is a hole, not an exclusion.
CHANGED_TOOL_EXCLUDED_FLAGS = {
    ("live_dashboard.py", "--port"): (
        "selects the socket the server mode listens on; server mode is out of scope"
    ),
}

#: The deferred read surfaces: tools the earlier release did not put under the
#: oracle. `live_dashboard.py` is served by the changed-tool matrix (one set of
#: cases for both); `mission_control_server.py` is not a changed tool, so its
#: rows live here and not in the matrix (a pinned tool that is not changed would
#: be a stale pin).
DEFERRED_SURFACE_MODES = {
    # The report's exit status follows this machine's live filesystem status
    # (0 healthy, 1 a warning or critical level), so both are pinned.
    "artifact_lifecycle.py": (
        _Mode("AL-H", ("--help",), (0,)),
        _Mode("AL-X", (UNRECOGNISED_FLAG,), (2,)),
        _Mode("AL-1", ("report", "--declarations", "lifecycle/declarations.json", "--no-git"), (0, 1)),
        _Mode("AL-2", ("report", "--declarations", "lifecycle/declarations.json", "--no-git",
                       "--json"), (0, 1)),
    ),
    "machine_admission.py": (
        _Mode("MA-H", ("--help",), (0,)),
        _Mode("MA-X", (UNRECOGNISED_FLAG,), (2,)),
        _Mode("MA-1", ("mode", "--log", "admission/log.jsonl", "--now", "{ADMISSION_NOW}"), (0,)),
        _Mode("MA-2", ("admit", "--log", "admission/log.jsonl", "--task", "admission/task.json",
                       "--date-policy", "admission/date-policy.json", "--now",
                       "{ADMISSION_NOW}"), (0,)),
        # A live-collector observation: it reads this machine's counters and the
        # volume holding the fixture. It is not fixture-backed.
        _Mode("MA-3", ("observe", "--volume", "."), (0,)),
    ),
    "evidence_put.py": (
        _Mode("EP-H", ("--help",), (0,)),
        _Mode("EP-X", (UNRECOGNISED_FLAG,), (2,)),
    ),
    "mission_control_server.py": (
        _Mode("MC-H", ("--help",), (0,)),
        _Mode("MC-X", (UNRECOGNISED_FLAG,), (2,)),
        _Mode("MC-1", _ONCE, (0,)),
        _Mode("MC-2", (*_ONCE, "--git-config", "git-config.json"), (0,)),
        _Mode("MC-3", (*_ONCE, "--stale-after", "60", "--derive-floor", "0", "--interval", "1",
                       "--assets-dir", "assets"), (0,)),
    ),
    "artifact_registry.py": (
        _Mode("AR-H", ("--help",), (0,)),
        _Mode("AR-X", (UNRECOGNISED_FLAG,), (2,)),
        _Mode("AR-1", ("show", *_REGISTRY_FLAGS, "--id", "{ARTIFACT_ID}"), (0,)),
        _Mode("AR-2", ("view", *_REGISTRY_FLAGS), (0,)),
        _Mode("AR-3", ("head", *_REGISTRY_FLAGS), (0,)),
        _Mode("AR-4", ("inspect", *_REGISTRY_FLAGS), (0,)),
    ),
}

#: Every deferred-surface mode id and, for the surfaces that tests below name,
#: the ids each one must cover.
#: Cases whose answer is JSON: it must parse, so a case that exits with the pinned
#: status but prints something else is not taken for the read having run.
_JSON_ANSWER_IDS = frozenset((
    "RT-2", "RT-7", "CO-2", "LD-1", "LD-2", "MC-1", "MC-2", "MC-3", "AL-2",
    "MA-1", "MA-2", "MA-3", "AR-1", "AR-2", "AR-3", "AR-4",
))
_LIVE_DASHBOARD_IDS = ("LD-H", "LD-X", "LD-1", "LD-2")
_MISSION_CONTROL_IDS = ("MC-H", "MC-X", "MC-1", "MC-2", "MC-3")


def _all_read_cases() -> list[tuple[str, _Mode]]:
    """Every (tool, mode) the new tests run, each id once: the changed-tool
    matrix, then the deferred rows the matrix does not already carry."""
    cases = [(tool, mode) for tool, modes in CHANGED_TOOL_READ_MODES.items() for mode in modes]
    cases += [(tool, mode) for tool, modes in DEFERRED_SURFACE_MODES.items() for mode in modes]
    return cases


# --- the fixture -------------------------------------------------------------

def _admission_observation(now: float) -> dict:
    """A recorded machine observation one minute before `now`. The time is the
    run clock, because the tool refuses a `--now` more than ten years from it."""
    return dict(_ADMISSION_OBSERVATION, observed_at=now - 60)


_ADMISSION_OBSERVATION = {
    "observed_at": 0, "source": "recorded", "platform": "darwin",
    "cpu_busy_pct": 10, "cpu_count": 10, "physical_mem_mb": 65536, "load_avg_1m": 0.2,
    "mem_pressure_level": "NORMAL", "mem_free_pct": 80, "swap_used_mb": 0, "gpu_util_pct": 0,
    "thermal": "NOMINAL", "disk_mb_s": 1, "on_battery": False, "battery_pct": 80,
    "low_power_mode": False, "disk_free_bytes": 100 * 1024 ** 3,
    "disk_total_bytes": 500 * 1024 ** 3,
}


def _clean_child_env(temp: "tuple[Path, Path] | None" = None) -> dict[str, str]:
    """The environment a read case runs in: the hermetic git settings of the
    fixture builder, bytecode writing off, and no `GIT_OPTIONAL_LOCKS` — an index
    refresh by a child git must stay visible to the snapshot, so the variable
    that would hide it is removed rather than inherited."""
    env = dict(os.environ)
    env.update(FIXTURE_GIT_ENV)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("GIT_OPTIONAL_LOCKS", None)
    if temp is not None:
        env["RP_TEMP_ROOT"], env["RP_TEMP_LEDGER"] = str(temp[0]), str(temp[1])
    return env


def _write_json(path: Path, document) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _git_output(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ("git", *args), cwd=str(cwd), capture_output=True, text=True, check=True,
        timeout=30, env=FIXTURE_GIT_ENV,
    ).stdout.strip()


def _build_read_fixture(root: Path) -> tuple[Path, dict[str, str]]:
    """The earlier fixture plus one of each file shape the new modes read, all
    inside the root. Returns the root and the run-time facts argv templates use.

    Everything is built BEFORE the first snapshot: the registry's `init` and
    `register` are setup here, never a case under test."""
    _build_fixture(root)
    admission_now = float(int(time.time()))
    facts: dict[str, str] = {
        "HEAD": _git_output(root / "repo", "rev-parse", "HEAD"),
        "ADMISSION_NOW": repr(admission_now),
    }

    # A continuation record the derivation accepts (the template's own wait
    # placeholders are refused), so the tools that read it reach their report.
    _write_json(root / "CONTINUATION.json", {
        "capability": "fixture capability", "updated_at": "2026-10-20T12:00:00+00:00",
        "actionable": [], "waits": [], "blockers": [], "budgets": {}, "evidence": {},
    })

    # A project contract that declares its provider, pinned by the manifest's
    # digest, and a cost policy: the join `routing.py --eligibility --project` reads.
    manifest_path = root / "providers" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    (root / "PROJECT-routing.yaml").write_text(
        "project:\n  name: fixture-project\n"
        "providers:\n"
        f"  - id: {manifest['provider_id']}\n"
        "    locator: providers/manifest.json\n"
        f"    digest: {hashlib.sha256(manifest_path.read_bytes()).hexdigest()}\n"
        "    note: \"fixture\"\n"
        "cost_policy:\n  authorised_pools:\n"
        f"    - {manifest['billing']['billing_pool_id']}\n"
        "  modes:\n"
        "    subscription: allow\n    local: allow\n"
        "    prepaid_existing: refuse\n    metered_api: refuse\n",
        encoding="utf-8",
    )

    _write_json(root / "discovery.json", {"models": [{"identifier": "model-one"}]})
    _write_json(root / "runtime-states.json", {
        "schema": "runtime-pack-provider-state-1", "observed_at": 900,
        "source": "fixture", "entries": [],
    })
    (root / "design.md").write_text("# Design\n\nA fixture design record.\n", encoding="utf-8")
    _write_json(root / "release-index.json", {"releases": []})
    (root / "home").mkdir()
    (root / "home" / "README.txt").write_text("fixture home\n", encoding="utf-8")
    (root / "assets").mkdir()
    (root / "assets" / "index.html").write_text("<!doctype html><title>fixture</title>\n",
                                                encoding="utf-8")
    (root / "page.html").write_text("<!doctype html><title>fixture</title>\n", encoding="utf-8")

    # The dashboard registry names the fixture itself as the project, whose
    # CONTINUATION.json is a real record; the git config names its repository.
    _write_json(root / "registry.json", {"projects": [{"name": "fixture", "root": str(root)}]})
    _write_json(root / "git-config.json", {
        "schema": "rp-mission-control-git-1",
        "repositories": [{"project_id": "fixture", "alias": "Fixture", "path": str(root / "repo"),
                          "ref": "HEAD", "classification": "DEMO"}],
    })

    # artifact_lifecycle: a declared root holding content, so a report that
    # cached anything would put it somewhere the snapshot or the audit sees.
    lifecycle_root = root / "lifecycle" / "scanned"
    lifecycle_root.mkdir(parents=True)
    (lifecycle_root / "old.bin").write_bytes(b"old data")
    (lifecycle_root / "other.bin").write_bytes(b"other data")
    _write_json(root / "lifecycle" / "declarations.json", {
        "roots": [{"path": str(lifecycle_root), "owner": "rp", "walk": True}],
        "rules": [{"glob": "*", "class": "CACHE", "regenerable_from": "recipe"}],
        "protect": [], "references": [], "evidence_indices": [],
    })

    # machine_admission: a non-empty log, a task profile and a date policy.
    admission = root / "admission"
    admission.mkdir()
    (admission / "log.jsonl").write_text(
        json.dumps(_admission_observation(admission_now)) + "\n", encoding="utf-8")
    _write_json(admission / "task.json", {
        "task_id": "candidate", "resource_class": "LIGHT",
        "peak_cpu_cores": 0.25, "peak_rss_mb": 512,
    })
    _write_json(admission / "date-policy.json", {"rules": [
        {"from": "2026-10-27", "classes": ["LIGHT"]},
        {"from": "2026-10-28", "classes": ["LIGHT", "NORMAL", "HEAVY"]},
    ]})

    # evidence_put: an evidence directory, so a scope opened before argument
    # refusal would show. Its positional form is never called.
    (root / "evidence").mkdir()
    (root / "evidence" / "existing.txt").write_text("evidence\n", encoding="utf-8")
    (root / "source.txt").write_text("source\n", encoding="utf-8")

    facts["ARTIFACT_ID"] = _register_one_artifact(root)
    return root, facts


def _register_one_artifact(root: Path) -> str:
    """The registry fixture: an empty ledger, `init`, one artifact file, `register`
    (shapes from the registry's own tests). Returns the new id."""
    (root / "artifact-registry-ledger.jsonl").write_bytes(b"")
    (root / "artifact.bin").write_text("fixture artifact\n", encoding="utf-8")
    tool = str(TOOLS_DIR / "artifact_registry.py")
    steps = (
        ("init", "--actor", "fixture", *_REGISTRY_FLAGS),
        ("register", "--path", "artifact.bin", "--kind", "fixture", "--campaign", "campaign-A",
         "--capability", "capability-A", "--actor", "fixture", *_REGISTRY_FLAGS),
    )
    output = ""
    for step in steps:
        done = subprocess.run(
            [sys.executable, "-B", tool, *step], cwd=str(root), capture_output=True,
            text=True, timeout=60, env=_clean_child_env(),
        )
        assert done.returncode == 0, f"registry setup {step[0]} failed:\n{done.stderr}"
        output = done.stdout
    return json.loads(output)["id"]


def _expand(argv: tuple, facts: dict[str, str]) -> list[str]:
    expanded = []
    for token in argv:
        for name, value in facts.items():
            token = token.replace("{" + name + "}", value)
        expanded.append(token)
    return expanded


def _run_plain(tool: str, argv: list[str], cwd: Path) -> subprocess.CompletedProcess:
    """A read case run as the tool would be run from a shell: its own process,
    `-B`, a clean environment."""
    return subprocess.run(
        [sys.executable, "-B", str(TOOLS_DIR / tool), *argv],
        cwd=str(cwd), capture_output=True, text=True, timeout=120, input="",
        env=_clean_child_env(),
    )


# --- the audit runner ----------------------------------------------------------

#: Written under `tmp_path`, outside the fixture root, and run as a script. It
#: executes one tool through `runpy.run_path(..., run_name="__main__")` inside a
#: `try`/`finally`, so the optional injection runs on a normal return, on a
#: `SystemExit` raised by argparse and on an exception alike, and it records what
#: THIS process did: write-mode opens, removals, renames, directory creation,
#: temporary-file creation, `socket.bind` audit events and calls of the wrapped
#: `socket.socket.listen`. It reports on stderr, as a final line.
_AUDIT_RUNNER = '''\
import atexit
import builtins
import io
import json
import os
import runpy
import shutil
import socket
import sys
import traceback

try:
    import fcntl
except ImportError:
    fcntl = None

SPEC = json.loads(sys.argv[1])
EVENTS = []
BUSY = [False]
WATCHED = (
    "os.remove", "os.rename", "os.mkdir", "os.rmdir", "shutil.rmtree", "tempfile.mkstemp",
    "tempfile.mkdtemp", "socket.bind", "os.truncate", "os.symlink", "os.link",
    "shutil.copyfile",
)


RESOLVED = []


def fd_path(descriptor):
    raw = fcntl.fcntl(descriptor, fcntl.F_GETPATH, bytes(1024))
    return raw.split(bytes(1))[0].decode("utf-8", "replace")


def resolve(name, descriptor):
    try:
        return os.path.join(fd_path(descriptor), str(name))
    except Exception:
        return str(name)


def settle(path, dir_fd=None, follow=False):
    """The path an event really names, resolved NOW, at event time: relative to the
    directory a descriptor refers to at this moment (or to the working directory),
    with every symlink in the directory part resolved, and the final component too
    when the call follows it. None when it cannot be resolved."""
    try:
        if isinstance(path, int) or path is None:
            return None
        path = os.fsdecode(os.fspath(path))
        if not os.path.isabs(path):
            base = fd_path(dir_fd) if isinstance(dir_fd, int) and dir_fd >= 0 else os.getcwd()
            path = os.path.join(base, path)
        if follow:
            return os.path.realpath(path)
        return os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
    except Exception:
        return None


PENDING = [None]
ORIGINAL_OS_OPEN = os.open


def recording_os_open(path, flags, mode=0o777, *, dir_fd=None):
    """`os.open` with the descriptor's directory resolved at call time, BEFORE the
    call, so the `open` audit event (which has no `dir_fd`) can be judged."""
    previous = PENDING[0]
    try:
        text = None if isinstance(path, int) else os.fsdecode(os.fspath(path))
    except Exception:
        text = None
    if text is not None:
        PENDING[0] = (text, settle(text, dir_fd, True))
    try:
        return ORIGINAL_OS_OPEN(path, flags, mode, dir_fd=dir_fd)
    finally:
        PENDING[0] = previous


os.open = recording_os_open
# The wrapper is `os.open` for the rest of the run, so it must also be what
# `os.supports_dir_fd` says supports a descriptor: a tool that asks must get the
# answer it would get unaudited.
os.supports_dir_fd.add(recording_os_open)
OPEN_SUPPORTS_DIR_FD = [os.open in os.supports_dir_fd]

DEFERRED = [None]
OPEN_CALL = [None]
ORIGINAL_OPEN = builtins.open


def descriptor_path(descriptor):
    """Where an open descriptor points, resolved now; None when it cannot be told."""
    try:
        if not isinstance(descriptor, int) or isinstance(descriptor, bool) or descriptor < 0:
            return None
        if fcntl is not None and hasattr(fcntl, "F_GETPATH"):
            return os.path.realpath(fd_path(descriptor))
        return os.path.realpath(os.readlink("/proc/self/fd/%d" % descriptor))
    except Exception:
        return None


def recording_open(*args, **kwargs):
    """`open` / `io.open`, noting, for the duration of the call, the name and whether
    an `opener` was given: the `open` audit event is emitted before any opener runs
    and carries neither a `dir_fd` nor the opener's descriptor."""
    previous = OPEN_CALL[0]
    target = args[0] if args else kwargs.get("file")
    opener = kwargs.get("opener", args[7] if len(args) > 7 else None)
    try:
        text = None if isinstance(target, int) else os.fsdecode(os.fspath(target))
    except Exception:
        text = None
    if text is not None:
        OPEN_CALL[0] = (text, opener is not None)
        if opener is not None:
            def checked(name, flags, _opener=opener, _text=text):
                # The `open` event preceded this opener. It is resolved ONLY from
                # the descriptor the opener RETURNS, after it returned: if the
                # opener raises, or returns something that is not a descriptor
                # whose path can be told, the event stays unresolved.
                descriptor = _opener(name, flags)
                entry = DEFERRED[0]
                if entry is not None and entry[0] == _text:
                    DEFERRED[0] = None
                    RESOLVED[entry[1]] = [descriptor_path(descriptor)]
                return descriptor

            if len(args) > 7:
                args = args[:7] + (checked,) + args[8:]
            else:
                kwargs["opener"] = checked
    try:
        return ORIGINAL_OPEN(*args, **kwargs)
    finally:
        OPEN_CALL[0] = previous
        DEFERRED[0] = None


builtins.open = recording_open
io.open = recording_open


def note(event, resolved=()):
    EVENTS.append(event)
    RESOLVED.append(list(resolved))


def hook(name, args):
    if BUSY[0]:
        return
    BUSY[0] = True
    try:
        if name == "open":
            deferred = False
            path, mode, flags = args
            text = None if isinstance(path, int) or path is None else os.fsdecode(os.fspath(path))
            if text is None:
                resolved = [None]
            elif PENDING[0] is not None and PENDING[0][0] == text:
                # The audit event does not carry `dir_fd`: only the wrapper around
                # `os.open`, which saw the descriptor, can say where this name points.
                resolved = [PENDING[0][1]]
            elif OPEN_CALL[0] is not None and OPEN_CALL[0][0] == text and OPEN_CALL[0][1]:
                # An `open(name, opener=...)`, a relative OR an absolute name: this event
                # precedes the opener, which decides what is opened. Unresolved (hence a
                # violation) until the descriptor the opener returns says, and for good
                # if the opener raises or that descriptor's path cannot be told.
                resolved = [None]
                deferred = True
            elif os.path.isabs(text):
                resolved = [settle(text, None, True)]
            elif OPEN_CALL[0] is not None and OPEN_CALL[0][0] == text and not OPEN_CALL[0][1]:
                # A plain `open(name)`: no `dir_fd` and no opener, so it is
                # cwd-relative by definition, and the cwd NOW is the one it uses.
                resolved = [settle(text, None, True)]
            else:
                # A relative name nobody resolved: never taken for a cwd-relative one.
                resolved = [None]
            note(["open", str(path), mode if isinstance(mode, str) else "",
                  flags if isinstance(flags, int) else -1], resolved)
            if deferred:
                DEFERRED[0] = (text, len(RESOLVED) - 1)
        elif name in ("os.remove", "os.rmdir") and isinstance(args[-1], int) and args[-1] >= 0:
            # Removal by name relative to an open directory: record the directory
            # the descriptor refers to, so the path is judged, not the bare name.
            note([name, resolve(args[0], args[-1])] + [str(item) for item in args[1:]],
                 [settle(args[0], args[-1])])
        elif name in WATCHED:
            if name in ("os.remove", "os.rmdir", "shutil.rmtree"):
                resolved = [settle(args[0], args[1] if len(args) > 1 else None)]
            elif name == "os.mkdir":
                resolved = [settle(args[0], args[2] if len(args) > 2 else None)]
            elif name in ("tempfile.mkdtemp", "tempfile.mkstemp"):
                resolved = [settle(args[0])]
            elif name == "os.truncate":
                resolved = [settle(args[0], None, True)]
            elif name == "os.rename":
                resolved = [settle(args[0], args[2] if len(args) > 2 else None),
                            settle(args[1], args[3] if len(args) > 3 else None)]
            elif name == "os.link":
                # The SOURCE is followed to its final target: a link to a symlink
                # gives the target's inode a new name.
                resolved = [settle(args[0], args[2] if len(args) > 2 else None, True),
                            settle(args[1], args[3] if len(args) > 3 else None)]
            elif name == "os.symlink":
                resolved = [settle(args[1], args[2] if len(args) > 2 else None)]
            elif name == "shutil.copyfile":
                resolved = [settle(args[1], None, True)]
            else:
                resolved = []
            note([name] + [str(item) for item in args], resolved)
        elif name == "subprocess.Popen":
            note(["subprocess.Popen", " ".join(str(item) for item in args[1])])
    finally:
        BUSY[0] = False


ORIGINAL_LISTEN = socket.socket.listen


def recording_listen(self, *positional, **named):
    # Records BEFORE delegating, so the call is seen whatever the delegation does.
    note(["listen", type(self).__name__])
    return ORIGINAL_LISTEN(self, *positional, **named)


socket.socket.listen = recording_listen


def inject(kind):
    if kind == "rewrite":
        with open(SPEC["target"], "ab") as handle:
            handle.write(b"rewritten by the control\\n")
    elif kind == "create":
        with open(SPEC["created"], "w", encoding="utf-8") as handle:
            handle.write("created by the control\\n")
    elif kind == "transient":
        with open(SPEC["created"], "w", encoding="utf-8") as handle:
            handle.write("created and removed by the control\\n")
        os.remove(SPEC["created"])
    elif kind == "outside":
        with open(SPEC["outside"], "w", encoding="utf-8") as handle:
            handle.write("written outside the fixture by the control\\n")
    elif kind == "bind":
        sys.audit("socket.bind", None, ("127.0.0.1", 0))
    elif kind == "listen":
        try:
            socket.socket.listen(object())
        except TypeError:
            pass
    elif kind == "symlink":
        os.symlink(SPEC["outside"], os.path.join(SPEC["root_dir"], "link"))
        with open(os.path.join(SPEC["root_dir"], "link", "escaped.txt"), "w", encoding="utf-8") as handle:
            handle.write("written through a symlink planted inside the root\\n")
    elif kind == "dirfdopen":
        os.chdir(SPEC["root_dir"])
        outside_fd = os.open(SPEC["outside"], os.O_RDONLY)
        os.close(os.open("escaped-dirfd.txt", os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=outside_fd))
        os.close(outside_fd)
        inside_fd = os.open(SPEC["root_dir"], os.O_RDONLY)
        os.close(os.open("inside-dirfd.txt", os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=inside_fd))
        os.close(inside_fd)
    elif kind == "relopen":
        os.chdir(SPEC["root_dir"])
        with open("plain-inside.txt", "w", encoding="utf-8") as handle:
            handle.write("a plain relative open, cwd inside the root")
        with open("opener-inside.txt", "w", encoding="utf-8",
                  opener=lambda name, flags: os.open(name, flags, 0o600)) as handle:
            handle.write("a relative open with an opener, inside the root")
        with io.open("io-opener-inside.txt", "w", encoding="utf-8",
                     opener=lambda name, flags: os.open(name, flags, 0o600)) as handle:
            handle.write("io.open with an opener, inside the root")
        outside_fd = os.open(SPEC["outside"], os.O_RDONLY)
        try:
            with open("opener-escaped.txt", "w", encoding="utf-8",
                      opener=lambda name, flags: os.open(name, flags, 0o600, dir_fd=outside_fd)) as handle:
                handle.write("the opener's descriptor is OUTSIDE the root")
        finally:
            os.close(outside_fd)
        os.chdir(SPEC["outside"])
        with open("plain-outside.txt", "w", encoding="utf-8") as handle:
            handle.write("a plain relative open after the cwd left the root")
    elif kind == "openerfd":
        os.chdir(SPEC["root_dir"])

        def fails(name, flags):
            return os.open(name, flags & ~os.O_CREAT, 0o600)

        try:
            open("opener-raises.txt", "w", encoding="utf-8", opener=fails)
        except OSError:
            pass

        def wrong_descriptor(name, flags):
            os.close(os.open(name, flags, 0o600))
            return os.open(SPEC["wrong_target"], os.O_WRONLY)

        with open("wrong-inside.txt", "w", encoding="utf-8", opener=wrong_descriptor) as handle:
            handle.write("the opener returned a descriptor to a file OUTSIDE the root")
    elif kind == "absopener":
        inside = os.path.join(SPEC["root_dir"], "abs-benign.txt")
        with open(inside, "w", encoding="utf-8",
                  opener=lambda name, flags: os.open(name, flags, 0o600)) as handle:
            handle.write("absolute in-root name, the opener returns that same file")
        inside = os.path.join(SPEC["root_dir"], "abs-wrong.txt")

        def wrong_absolute(name, flags):
            os.close(os.open(name, flags, 0o600))
            return os.open(SPEC["wrong_target"], os.O_WRONLY)

        with open(inside, "w", encoding="utf-8", opener=wrong_absolute) as handle:
            handle.write("absolute in-root name, the opener returns an OUTSIDE file")
    elif kind == "linkchain":
        root_dir = SPEC["root_dir"]
        os.symlink(os.path.join(SPEC["outside"], "target.txt"), os.path.join(root_dir, "sl"))
        os.link(os.path.join(root_dir, "sl"), os.path.join(root_dir, "hard"))
        with open(os.path.join(root_dir, "hard"), "w", encoding="utf-8") as handle:
            handle.write("written through an in-root name of an outside inode")
        os.remove(os.path.join(root_dir, "hard"))
        os.remove(os.path.join(root_dir, "sl"))
    elif kind == "fdremove":
        scratch = SPEC["scratch"]
        os.mkdir(scratch)
        with open(os.path.join(scratch, "victim.txt"), "w", encoding="utf-8") as handle:
            handle.write("victim\\n")
        descriptor = os.open(scratch, os.O_RDONLY)
        try:
            os.remove("victim.txt", dir_fd=descriptor)
        finally:
            os.close(descriptor)
        os.rmdir(scratch)
    elif kind == "events":
        scratch = SPEC["scratch"]
        os.mkdir(scratch)
        first = os.path.join(scratch, "first.txt")
        with open(first, "w", encoding="utf-8") as handle:
            handle.write("plant\\n")
        os.rename(first, os.path.join(scratch, "second.txt"))
        os.truncate(os.path.join(scratch, "second.txt"), 0)
        os.symlink("second.txt", os.path.join(scratch, "symlink"))
        os.link(os.path.join(scratch, "second.txt"), os.path.join(scratch, "hardlink"))
        shutil.copyfile(os.path.join(scratch, "second.txt"), os.path.join(scratch, "copy"))
        os.remove(os.path.join(scratch, "copy"))
        sys.audit("tempfile.mkstemp", os.path.join(scratch, "simulated"))
        sys.audit("tempfile.mkdtemp", os.path.join(scratch, "simulated-directory"))
        nested = os.path.join(scratch, "nested")
        os.mkdir(nested)
        shutil.rmtree(nested)
        shutil.rmtree(scratch)


code = 0
path_taken = "return"


def report_events():
    sys.stderr.write("\\nAUDIT-REPORT " + json.dumps(
        {"exit": code, "path": path_taken, "events": EVENTS, "resolved": RESOLVED,
         "open_supports_dir_fd": [OPEN_SUPPORTS_DIR_FD[0], os.open in os.supports_dir_fd]}) + "\\n")


# Registered BEFORE the tool runs: exit handlers run last-registered-first, so
# this one runs after every handler the tool registers and sees what they do.
atexit.register(report_events)
sys.addaudithook(hook)
sys.argv = [SPEC["tool"], *SPEC["argv"]]
sys.path.insert(0, os.path.dirname(SPEC["tool"]))
os.chdir(SPEC["cwd"])
try:
    try:
        runpy.run_path(SPEC["tool"], run_name="__main__")
    except SystemExit as stop:
        path_taken = "exit"
        if stop.code is None:
            code = 0
        elif isinstance(stop.code, int):
            code = stop.code
        else:
            sys.stderr.write(str(stop.code) + "\\n")
            code = 1
    except BaseException:
        path_taken = "exception"
        traceback.print_exc()
        code = 70
    finally:
        inject(SPEC.get("inject"))
finally:
    pass
sys.exit(code)
'''

#: Every audit event the runner watches, as the event names it records.
AUDITED_EVENTS = (
    "os.remove", "os.rename", "os.mkdir", "os.rmdir", "shutil.rmtree", "tempfile.mkstemp",
    "tempfile.mkdtemp", "socket.bind", "os.truncate", "os.symlink", "os.link",
    "shutil.copyfile", "listen",
)

#: Write-mode opens the tool may legitimately make, with the reason. Every entry
#: is printed when it is used. The null device is opened for writing by the
#: standard library whenever a child process is given no stderr.
AUDIT_WRITE_OPEN_ALLOWLIST = {
    os.devnull: "the standard library's null device, opened when a child process is started",
}

_WRITE_OPEN_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC

#: Case-specific allowances, each with its reason, printed when used. MC-2 asks
#: the git observation layer to look at the configured repository, and that layer
#: makes its own temporary working directories under the declared temporary root
#: and appends to the declared temporary ledger, in this process. The case is given
#: a TEST-PRIVATE root (fresh, empty, under `tmp_path`) and ledger, so nobody else's
#: scope can be in it. The allowance is pure containment on the path the runner
#: resolved at event time: strictly inside that root, plus append-only opens of
#: that ledger. After the run the root must be empty again and the ledger must
#: only have grown by complete lines.
AUDIT_CASE_ALLOWLIST = {
    "MC-2": "writes strictly inside the test-private declared temporary root, and appends to its ledger",
}


def _strictly_inside(path: "str | None", root: str) -> bool:
    """Whether an event-time resolved path is strictly inside the root: never the
    root itself and never its parent."""
    if not path or not os.path.isabs(path):
        return False
    real_root = os.path.realpath(root)
    return path != real_root and path.startswith(real_root + os.sep)


def _is_append_open(mode: str, flags: int) -> bool:
    """An open that can only append: mode `a` without `w`, `x` or `+`, or, for an
    `os.open`, `O_APPEND` without `O_TRUNC`, `O_EXCL` or `O_RDWR`."""
    if mode:
        return "a" in mode and not any(letter in mode for letter in "wx+")
    return (flags >= 0 and bool(flags & os.O_APPEND)
            and not flags & (os.O_TRUNC | os.O_EXCL | os.O_RDWR))


def _case_allows(event: list, root: str | None, ledger: str | None) -> bool:
    """Pure containment, on the path the runner resolved at event time. The case
    allowance covers a write, creation or removal only if its resolved path is
    STRICTLY inside the test-private declared temporary root, and an open of the
    declared ledger only if it can only append. A name that was not resolved is
    never allowed."""
    resolved = getattr(event, "resolved", None)
    if not root or not resolved or any(path is None for path in resolved):
        return False
    if event[0] == "open" and ledger and resolved[0] == os.path.realpath(ledger):
        return _is_append_open(event[2], event[3])
    return all(_strictly_inside(path, root) for path in resolved)


def _is_write_open(mode: str, flags: int) -> bool:
    if any(letter in mode for letter in "wax+"):
        return True
    return flags >= 0 and bool(flags & _WRITE_OPEN_FLAGS)


def _audit_violations(events: list, mode_id: str | None = None, *, root: str | None = None,
                      ledger: str | None = None, record: dict | None = None) -> list[str]:
    """Events a read must not produce, at any path, minus the printed allowlists:
    the null device everywhere, and, for the cases named in `AUDIT_CASE_ALLOWLIST`,
    what `_case_allows` covers (containment in the test-private temporary root and
    appends to its ledger). `root` and `ledger` default to the ones the run was
    given; `record`, if given, collects the allowed events' resolved paths by kind."""
    root = root if root is not None else getattr(events, "temp_root", None)
    ledger = ledger if ledger is not None else getattr(events, "temp_ledger", None)
    found = []
    allowed: dict[str, int] = {}
    for event in events:
        name = event[0]
        if mode_id in AUDIT_CASE_ALLOWLIST and name not in ("listen", "socket.bind") \
                and _case_allows(event, root, ledger):
            allowed[name] = allowed.get(name, 0) + 1
            if record is not None:
                record.setdefault(name, []).append(list(event.resolved))
            continue
        if name == "open":
            _, path, mode, flags = event
            if _is_write_open(mode, flags) and path not in AUDIT_WRITE_OPEN_ALLOWLIST:
                found.append(f"open for writing: {path} (mode {mode!r}, flags {flags})")
        elif name in AUDITED_EVENTS:
            found.append(" ".join(str(part) for part in event))
    if allowed:
        print(f"{mode_id}: allowlisted ({AUDIT_CASE_ALLOWLIST[mode_id]}), events by kind: {allowed}")
    return found


def _child_argv_recorded(events: list) -> list[str]:
    return [event[1] for event in events if event[0] == "subprocess.Popen"]


class _Ev(list):
    """One audit event, with the path(s) the runner resolved for it AT EVENT TIME."""

    def __init__(self, items, resolved=None):
        super().__init__(items)
        self.resolved = resolved


class _Events(list):
    """The events of one run, with the temporary root and ledger the tool was given."""

    temp_root: "str | None" = None
    temp_ledger: "str | None" = None


def _private_temp(tmp_path: Path) -> "tuple[Path, Path]":
    """A TEST-PRIVATE declared temporary root and ledger for one run: a fresh
    directory under `tmp_path`, asserted empty, and a ledger path beside it (outside
    the root) that does not exist. Nobody else uses that root."""
    number = 0
    while (tmp_path / f"private-temp-{number}").exists():
        number += 1
    base = tmp_path / f"private-temp-{number}"
    base.mkdir()
    root = base / "root"
    root.mkdir(mode=0o700)
    ledger = base / "ledger.jsonl"
    assert not any(root.iterdir()), "the private temporary root must start empty"
    assert not ledger.exists(), "the private ledger must not exist before the run"
    return root, ledger


def _check_private_temp_after(root: Path, ledger: Path, ledger_before: bytes) -> None:
    """After the run: the private root is EMPTY again (every scope the tool made was
    removed by the tool) and the ledger only grew by complete appended lines."""
    left = sorted(entry.name for entry in root.iterdir())
    assert not left, f"the tool left entries in the declared temporary root: {left}"
    data = ledger.read_bytes() if ledger.exists() else b""
    assert data.startswith(ledger_before), "the ledger's earlier bytes changed"
    assert data == b"" or data.endswith(b"\n"), "the ledger holds an incomplete line"


def _run_audited(tmp_path: Path, tool_path: Path, argv: list[str], cwd: Path, *,
                 inject: str | None = None, temp: "tuple[Path, Path] | None" = None,
                 **spec_extra) -> tuple[subprocess.CompletedProcess, dict]:
    """Run one tool under the audit runner. `spec_extra` names the injection's
    paths (`target`, `created`, `outside`, `scratch`)."""
    runner = tmp_path / "audit_runner.py"
    if not runner.exists():
        runner.write_text(_AUDIT_RUNNER, encoding="utf-8")
    spec = {"tool": str(tool_path), "argv": argv, "cwd": str(cwd), "inject": inject, **spec_extra}
    done = subprocess.run(
        [sys.executable, "-B", str(runner), json.dumps(spec)],
        cwd=str(cwd), capture_output=True, text=True, timeout=180, input="",
        env=_clean_child_env(temp),
    )
    marked = [line for line in done.stderr.splitlines() if line.startswith("AUDIT-REPORT ")]
    assert marked, f"the audit runner reported nothing:\n{done.stderr}"
    report = json.loads(marked[-1][len("AUDIT-REPORT "):])
    events = _Events(_Ev(event, resolved) for event, resolved in zip(report["events"], report["resolved"]))
    env = _clean_child_env(temp)
    events.temp_root, events.temp_ledger = env.get("RP_TEMP_ROOT"), env.get("RP_TEMP_LEDGER")
    report["events"] = events
    return done, report


def _run_audited_case(tmp_path: Path, tool: str, mode: _Mode, facts: dict[str, str],
                      root: Path) -> tuple[subprocess.CompletedProcess, dict]:
    """A read case under the audit runner, with its ANSWER pinned too: the audited
    exit status (and, where the case prints JSON, that it parses), so an early
    refusal cannot stand in for the read path being exercised."""
    temp = _private_temp(tmp_path) if mode.id in AUDIT_CASE_ALLOWLIST else None
    done, report = _run_audited(tmp_path, TOOLS_DIR / tool, _expand(mode.argv, facts), root,
                                temp=temp)
    if temp is not None:
        _check_private_temp_after(temp[0], temp[1], b"")
    _check_answer(tool, mode, report["exit"], done.stdout, done.stderr)
    print(f"OBSERVED-EXIT {tool} {mode.id} {report['exit']}")
    return done, report


# --- shared checks ---------------------------------------------------------------


def _check_answer(tool: str, mode: _Mode, result_exit: int, stdout: str, stderr: str) -> None:
    """What every read case must satisfy besides leaving the root alone: the
    pinned exit status, no traceback, and for the help and flag-refusal cases the
    same statement of the answer the earlier cases require."""
    label = f"{tool} {mode.id} {list(mode.argv)}"
    assert "Traceback" not in stderr, f"{label} raised instead of answering:\n{stderr}"
    assert result_exit in mode.exits, (
        f"{label} exited {result_exit}, pinned to {mode.exits}:\n{stderr}"
    )
    if mode.id in _JSON_ANSWER_IDS:
        try:
            json.loads(stdout)
        except ValueError:
            raise AssertionError(f"{label} printed no JSON that parses:\n{stdout[:300]}") from None
    if mode.id.endswith("-H"):
        assert "usage" in (stdout + stderr).lower(), f"{label} printed no usage"
    if mode.id.endswith("-X"):
        assert result_exit != 0, f"{label} accepted {UNRECOGNISED_FLAG} as if it were valid"


def _observations_digest() -> str:
    return hashlib.sha256((ROOT / "policy" / "observations.jsonl").read_bytes()).hexdigest()


def _run_cases_plain(cases: list[tuple[str, _Mode]], root: Path, facts: dict[str, str]) -> None:
    """Each case: snapshot, run, snapshot, and nothing different over the whole
    root. An audit-only case is also held to the digest of the pack file it reads."""
    for tool, mode in cases:
        label = f"{tool} {mode.id}"
        before = _snapshot(root)
        digest_before = _observations_digest() if mode.scope == SCOPE_AUDIT_ONLY else None
        result = _run_plain(tool, _expand(mode.argv, facts), root)
        after = _snapshot(root)
        changed = _differences(before, after)
        assert not changed, f"{label}: no write was expected, but the fixture differs at: {changed}"
        new_paths = sorted(set(after) - set(before))
        assert not any(path.endswith((".tmp", ".lock", ".bak")) for path in new_paths), (
            f"{label} created residue: {new_paths}"
        )
        if digest_before is not None:
            assert _observations_digest() == digest_before, (
                f"{label}: policy/observations.jsonl differs after the read"
            )
        _check_answer(tool, mode, result.returncode, result.stdout, result.stderr)


def _cases_for(tool_table: dict, tool: str, ids: tuple[str, ...]) -> list[tuple[str, _Mode]]:
    modes = {mode.id: mode for mode in tool_table[tool]}
    assert set(ids) <= set(modes), f"{tool}: modes {sorted(set(ids) - set(modes))} are not declared"
    return [(tool, modes[mode_id]) for mode_id in ids]


def _live_dashboard_cases() -> list[tuple[str, _Mode]]:
    return _cases_for(CHANGED_TOOL_READ_MODES, "live_dashboard.py", _LIVE_DASHBOARD_IDS)


def _once_cases_are_socket_free(tmp_path: Path, root: Path, facts: dict[str, str],
                                cases: list[tuple[str, _Mode]]) -> None:
    """The `--once` cases run once more under the audit runner: no `socket.bind`
    audit event and no call of the wrapped `socket.socket.listen`, and no other
    write event at any path."""
    for tool, mode in cases:
        label = f"{tool} {mode.id}"
        before = _snapshot(root)
        done, report = _run_audited_case(tmp_path, tool, mode, facts, root)
        names = [event[0] for event in report["events"]]
        assert "socket.bind" not in names and "listen" not in names, (
            f"{label}: a socket was bound or listened on: {report['events']}"
        )
        violations = _audit_violations(report["events"], mode.id)
        assert not violations, f"{label}: write events observed by the audit runner: {violations}"
        assert not _differences(before, _snapshot(root)), f"{label}: the fixture differs"
        _check_answer(tool, mode, report["exit"], done.stdout, done.stderr)


# --- the tests ---------------------------------------------------------------------


def test_artifact_lifecycle_report_is_byte_readonly(tmp_path):
    """Help, the unrecognised flag and `report --no-git` (text and JSON) over
    declarations naming a directory INSIDE the fixture that holds content — so a
    report that cached anything would land in the snapshot or the audit log.
    `--out`, which creates a file, is not a case. No write observed by the
    snapshot or the audit runner."""
    root, facts = _build_read_fixture(tmp_path / "fixture")
    cases = [("artifact_lifecycle.py", mode) for mode in DEFERRED_SURFACE_MODES["artifact_lifecycle.py"]]
    assert {mode.id for _, mode in cases} == {"AL-H", "AL-X", "AL-1", "AL-2"}
    _run_cases_plain(cases, root, facts)
    for tool, mode in cases:
        violations = _audit_violations(
            _run_audited_case(tmp_path, tool, mode, facts, root)[1]["events"],
            mode.id)
        assert not violations, f"{tool} {mode.id}: write events observed: {violations}"
    assert (root / "lifecycle" / "scanned" / "old.bin").read_bytes() == b"old data"


def test_machine_admission_read_verbs_are_byte_readonly(tmp_path):
    """Help, the unrecognised flag, `mode --log`, `admit --log --task --date-policy`
    and `observe --volume` without `--append`, over a non-empty log inside the
    fixture. `observe` reads the LIVE collector (this machine's counters and the
    fixture's volume): its case is a live-collector observation, not a
    fixture-backed one, and it must leave the log byte-identical too."""
    root, facts = _build_read_fixture(tmp_path / "fixture")
    cases = [("machine_admission.py", mode) for mode in DEFERRED_SURFACE_MODES["machine_admission.py"]]
    assert {mode.id for _, mode in cases} == {"MA-H", "MA-X", "MA-1", "MA-2", "MA-3"}
    log_before = (root / "admission" / "log.jsonl").read_bytes()
    assert log_before, "the admission log must be non-empty for this case to mean anything"
    _run_cases_plain(cases, root, facts)
    for tool, mode in cases:
        live = " (a live-collector observation, not a fixture-backed one)" if mode.id == "MA-3" else ""
        done, report = _run_audited_case(tmp_path, tool, mode, facts, root)
        violations = _audit_violations(report["events"], mode.id)
        assert not violations, f"{tool} {mode.id}{live}: write events observed: {violations}"
        print(f"{tool} {mode.id}{live}: child argv recorded:", _child_argv_recorded(report["events"]))
    assert (root / "admission" / "log.jsonl").read_bytes() == log_before


def test_evidence_put_nonwrite_modes_are_byte_readonly(tmp_path):
    """Help and the unrecognised flag only: the positional form is the tool's one
    action and it writes, so it is never called here. The fixture holds an
    evidence directory, so a scope opened before argument refusal would show."""
    root, facts = _build_read_fixture(tmp_path / "fixture")
    cases = [("evidence_put.py", mode) for mode in DEFERRED_SURFACE_MODES["evidence_put.py"]]
    assert {mode.id for _, mode in cases} == {"EP-H", "EP-X"}
    assert all(len(mode.argv) == 1 for _, mode in cases), "a positional form must not be a case"
    assert (root / "evidence" / "existing.txt").is_file()
    _run_cases_plain(cases, root, facts)
    for tool, mode in cases:
        violations = _audit_violations(
            _run_audited_case(tmp_path, tool, mode, facts, root)[1]["events"],
            mode.id)
        assert not violations, f"{tool} {mode.id}: write events observed: {violations}"


def test_live_dashboard_once_is_byte_readonly(tmp_path):
    """LD-H, LD-X, LD-1 and LD-2 over a registry naming the fixture project, which
    holds a real `CONTINUATION.json`. Under the audit runner there is no
    `socket.bind` event and no call of the wrapped `socket.socket.listen`."""
    root, facts = _build_read_fixture(tmp_path / "fixture")
    cases = _live_dashboard_cases()
    assert json.loads((root / "registry.json").read_text())["projects"][0]["root"] == str(root)
    assert (root / "CONTINUATION.json").is_file()
    _run_cases_plain(cases, root, facts)
    _once_cases_are_socket_free(tmp_path, root, facts, cases)


def test_mission_control_once_is_byte_readonly(tmp_path):
    """MC-H, MC-X, MC-1, MC-2 and MC-3: the same socket guard, and MC-2 (one
    bounded git observation of the configured repository, by child processes)
    must leave the fixture repository's `.git` byte-identical — an index refresh
    would show. Child git effects are observed only through that snapshot and the
    recorded argv; a create-then-remove by the child is not observed."""
    root, facts = _build_read_fixture(tmp_path / "fixture")
    cases = _cases_for(DEFERRED_SURFACE_MODES, "mission_control_server.py", _MISSION_CONTROL_IDS)
    git_before = {path: digest for path, digest in _snapshot(root).items() if path.startswith("repo/.git/")}
    assert git_before, "the fixture repository's .git must be inside the snapshotted root"
    _run_cases_plain(cases, root, facts)
    _once_cases_are_socket_free(tmp_path, root, facts, cases)
    git_after = {path: digest for path, digest in _snapshot(root).items() if path.startswith("repo/.git/")}
    assert git_after == git_before, (
        f".git differs after the Mission Control reads: {_differences(git_before, git_after)}"
    )
    done, report = _run_audited_case(tmp_path, "mission_control_server.py", cases[3][1],
                                     facts, root)
    record: dict = {}
    assert not _audit_violations(report["events"], "MC-2", record=record)
    temp_root = report["events"].temp_root

    def shown(text: str) -> str:
        return str(text).replace(os.path.realpath(temp_root), "<TMP>").replace(temp_root, "<TMP>").replace(str(root), "<FIXTURE>")

    print("MC-2-RECORD child argv (full):", json.dumps([shown(a) for a in _child_argv_recorded(report["events"])]))
    print("MC-2-RECORD allowlisted event counts:", {k: len(v) for k, v in sorted(record.items())})
    print("MC-2-RECORD allowlisted paths:", json.dumps(sorted({shown(item[0]) for v in record.values() for item in v if item})))


def test_artifact_registry_read_verbs_are_byte_readonly(tmp_path):
    """Help, the unrecognised flag, `show --id`, `view`, `head` and `inspect` on
    a registry holding one registered artifact. The reads SUCCEED (exit 0, JSON
    that parses, `show` returning that id's entry), and the generation files, the
    ledger and `ARTIFACTS.lock` are unchanged, with no write-mode open of the
    lock."""
    root, facts = _build_read_fixture(tmp_path / "fixture")
    cases = [("artifact_registry.py", mode) for mode in DEFERRED_SURFACE_MODES["artifact_registry.py"]]
    assert {mode.id for _, mode in cases} == {"AR-H", "AR-X", "AR-1", "AR-2", "AR-3", "AR-4"}
    registry_files = {path for path in _snapshot(root) if path.startswith("artifact-registry")}
    assert any(path.endswith("ARTIFACTS.lock") for path in registry_files), (
        f"the registry's lock file must exist before the reads: {sorted(registry_files)}"
    )
    assert "artifact-registry-ledger.jsonl" in registry_files
    _run_cases_plain(cases, root, facts)
    for tool, mode in cases:
        argv = _expand(mode.argv, facts)
        done, report = _run_audited_case(tmp_path, tool, mode, facts, root)
        violations = _audit_violations(report["events"], mode.id)
        assert not violations, f"{tool} {mode.id}: write events observed: {violations}"
        lock_writes = [event for event in report["events"] if event[0] == "open"
                       and event[1].endswith("ARTIFACTS.lock") and _is_write_open(event[2], event[3])]
        assert not lock_writes, f"{mode.id}: a write-mode open of the lock was observed: {lock_writes}"
        if mode.id in {"AR-1", "AR-2", "AR-3", "AR-4"}:
            assert report["exit"] == 0, f"{mode.id} must succeed, exited {report['exit']}:\n{done.stderr}"
            parsed = json.loads(done.stdout)
            if mode.id == "AR-1":
                assert facts["ARTIFACT_ID"] in json.dumps(parsed), "show must return the registered id's entry"
                assert parsed.get("id", facts["ARTIFACT_ID"]) == facts["ARTIFACT_ID"]


def _tools_changed_since(root: Path, base: str, tools_dir: Path) -> set[str]:
    """The tools whose bytes differ from `<base>:tools/<name>`, or that `<base>`
    does not have (a new tool is a changed tool). Compared the way the release
    test compares, with `git show` and the working file; no `git diff`, no index.
    `GIT_OPTIONAL_LOCKS=0` is set for these children only."""
    env = dict(FIXTURE_GIT_ENV)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    changed = set()
    for path in sorted(tools_dir.glob("*.py")):
        shown = subprocess.run(
            ["git", "show", f"{base}:tools/{path.name}"], cwd=str(root), capture_output=True,
            timeout=30, env=env,
        )
        if shown.returncode != 0 or shown.stdout != path.read_bytes():
            changed.add(path.name)
    return changed


#: A braced list of names that argparse prints for subcommands: not preceded by an
#: option (`--purpose {A,B}` is that option's choices) and followed by `...` in the
#: usage line (a positional whose metavar is `{path}` is not a subcommand).
_SUBCOMMANDS = re.compile(
    r"(?:^|[\s\[])(--[\w-]+\s+)?\{([\w-]+(?:,[\w-]+)*)\}\s+\.\.\.", re.MULTILINE)

#: This inventory's own recogniser for the flags a help text names, stricter than
#: the earlier release's `_FLAG_TOKEN` (which is left as it is): it also sees
#: flags with digits and underscores, which a lowercase-and-hyphen pattern misses.
_INVENTORY_FLAG = re.compile(r"(?<![\w-])(--[A-Za-z][A-Za-z0-9_-]*)(?![\w-])")


def _selected_command(argv: tuple) -> str | None:
    """The command an argv selects: its first token that is not an option. The
    changed-tool matrix puts the command first, so a name appearing later in an
    argv (as an option's value, say) does not count as selecting it."""
    for token in argv:
        if not token.startswith("-"):
            return token
    return None


def _inventory_gaps(*, matrix: dict, pinned_ids: tuple, no_cli: tuple, excluded: dict,
                    changed: set, tools_dir: Path, cwd: Path) -> list[str]:
    """Every way the pinned inventory fails to account for the changed tools.
    Each gap is one exact string, so a control can assert the exact id.

      * `stale-pin:<tool>`            a pinned tool is not changed
      * `unclassified:<tool>`         a changed tool is neither in the matrix nor the no-CLI pin
      * `missing-mode:<id>`           a pinned id is not a row of the matrix
      * `unpinned-mode:<id>`          a matrix row's id is not in the pinned ids
      * `unused-flag:<tool>:<flag>`   a help-named flag no matrix argv uses and no exclusion covers
      * `unlisted-subcommand:<tool>:<name>`  a listed subcommand no matrix argv uses
      * `no-cli-has-a-cli:<tool>` / `cli-without-main:<tool>`  the pin and the code disagree
    """
    gaps: list[str] = []
    pinned_tools = set(matrix) | set(no_cli)
    for tool in sorted(pinned_tools - changed):
        gaps.append(f"stale-pin:{tool}")
    for tool in sorted(changed - pinned_tools):
        gaps.append(f"unclassified:{tool}")
    rows = [mode for modes in matrix.values() for mode in modes]
    row_ids = [mode.id for mode in rows]
    for mode_id in pinned_ids:
        if mode_id not in row_ids:
            gaps.append(f"missing-mode:{mode_id}")
    for mode_id in row_ids:
        if mode_id not in pinned_ids:
            gaps.append(f"unpinned-mode:{mode_id}")
    for tool in no_cli:
        if _MAIN_BLOCK.search((tools_dir / tool).read_text(encoding="utf-8")):
            gaps.append(f"no-cli-has-a-cli:{tool}")
    for tool, modes in sorted(matrix.items()):
        if tool not in changed:
            continue
        if not _MAIN_BLOCK.search((tools_dir / tool).read_text(encoding="utf-8")):
            gaps.append(f"cli-without-main:{tool}")
            continue
        helped = subprocess.run(
            [sys.executable, "-B", str(tools_dir / tool), "--help"], cwd=str(cwd),
            capture_output=True, text=True, timeout=60, env=_clean_child_env(), input="",
        )
        text = helped.stdout + helped.stderr
        used = {token for mode in modes for token in mode.argv}
        selected = {_selected_command(mode.argv) for mode in modes}
        for flag in sorted(set(_INVENTORY_FLAG.findall(text)) - {"--help"}):
            if flag not in used and (tool, flag) not in excluded:
                gaps.append(f"unused-flag:{tool}:{flag}")
        for option, group in _SUBCOMMANDS.findall(text):
            if option:
                continue
            for name in group.split(","):
                if name not in selected:
                    gaps.append(f"unlisted-subcommand:{tool}:{name}")
    for key, reason in excluded.items():
        if not (isinstance(reason, str) and reason.strip()):
            gaps.append(f"exclusion-without-reason:{key[0]}:{key[1]}")
    return list(dict.fromkeys(gaps))


def _write_synthetic_tool(path: Path, subcommands: tuple = (), flags: tuple = (),
                          metavar: str | None = None) -> None:
    """A tiny argparse tool with the given subcommands and flags, for controls."""
    lines = ["import argparse", "", "if __name__ == \"__main__\":",
             "    parser = argparse.ArgumentParser(prog=\"synth.py\")"]
    lines += [f"    parser.add_argument(\"{flag}\", action=\"store_true\")" for flag in flags]
    if metavar:
        lines.append(f"    parser.add_argument(\"target\", metavar=\"{metavar}\")")
    if subcommands:
        lines.append("    sub = parser.add_subparsers(dest=\"verb\", required=True)")
        lines += [f"    sub.add_parser(\"{name}\")" for name in subcommands]
    lines.append("    parser.parse_args()")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _synthetic_inventory_repo(tmp_path: Path) -> Path:
    """A synthetic repository whose committed `tools/synth.py` has subcommands
    `a` and `b`, and whose working copy has gained `c`."""
    repo = tmp_path / "synthetic"
    (repo / "tools").mkdir(parents=True)
    _run_git(repo, "-c", "init.defaultBranch=main", "init", "-q")
    template = (
        "import argparse\n\n"
        "if __name__ == \"__main__\":\n"
        "    parser = argparse.ArgumentParser(prog=\"synth.py\")\n"
        "    sub = parser.add_subparsers(dest=\"verb\", required=True)\n"
        "    for name in ({names}):\n"
        "        sub.add_parser(name)\n"
        "    parser.parse_args()\n"
    )
    (repo / "tools" / "synth.py").write_text(template.format(names='"a", "b"'), encoding="utf-8")
    _run_git(repo, "add", "tools/synth.py")
    _run_git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "base")
    (repo / "tools" / "synth.py").write_text(template.format(names='"a", "b", "c"'), encoding="utf-8")
    return repo


def test_changed_tools_without_a_cli_are_exactly_the_expected_set():
    """The changed-tool no-CLI pin, beside `TOOLS_WITHOUT_A_CLI` and not instead of
    it: `activity.py` is a changed library, and every matrix tool is a CLI."""
    assert CHANGED_TOOLS_WITHOUT_A_CLI == ("activity.py",)
    for tool in CHANGED_TOOLS_WITHOUT_A_CLI:
        assert not _MAIN_BLOCK.search((TOOLS_DIR / tool).read_text(encoding="utf-8")), (
            f"{tool} gained a `__main__` block: it needs read modes in the matrix"
        )
    for tool in CHANGED_TOOL_READ_MODES:
        assert _MAIN_BLOCK.search((TOOLS_DIR / tool).read_text(encoding="utf-8")), (
            f"{tool} is in the matrix but has no `__main__` block"
        )


def test_changed_tool_read_inventory_is_complete_and_byte_readonly(tmp_path):
    """The changed tools are computed (bytes at the manifest's baseline against the
    working tree) and every one is either in the pinned matrix or in the no-CLI
    pin; every flag a changed tool's `--help` names is used by a matrix argv or
    excluded with a reason; the cases the file runs are exactly the matrix rows.
    Negative controls on synthetic inputs prove the completeness function
    reports what it should: an option-selected mode (RT-7, not a subcommand), an
    unclassified help flag, an undeclared subcommand, and the parser shapes a
    narrow pattern misses (a single subcommand, a flag with digits or an
    underscore, a command named only as an option's value).

    What the RT-7 control does and does not show: it catches a row that is
    removed from the matrix while its second hand-written pin (the id list)
    remains. It cannot discover an option combination that is removed from BOTH
    hand-written lists, nor a mode neither list ever named; for a flag nothing
    uses, the help-derived flag check is the independent instrument. Then every matrix row
    is run against the fixture: no write observed by the snapshot or the audit
    runner (an audit-only row is judged by the audit runner and the digest of the
    pack file it reads)."""
    manifest = json.loads((ROOT / "PACK_MANIFEST.json").read_text(encoding="utf-8"))
    base = re.match(r"[0-9a-f]{40}", str(manifest.get("baseline_revision") or ""))
    assert base, "PACK_MANIFEST.json baseline_revision does not begin with a full revision"
    root, facts = _build_read_fixture(tmp_path / "fixture")

    # (a), (b), (c): the real inventory.
    changed = _tools_changed_since(ROOT, base.group(0), TOOLS_DIR)
    gaps = _inventory_gaps(
        matrix=CHANGED_TOOL_READ_MODES, pinned_ids=CHANGED_TOOL_MODE_IDS,
        no_cli=CHANGED_TOOLS_WITHOUT_A_CLI, excluded=CHANGED_TOOL_EXCLUDED_FLAGS,
        changed=changed, tools_dir=TOOLS_DIR, cwd=root,
    )
    assert not gaps, f"the changed-tool inventory has gaps: {gaps}"
    declared = [mode.id for _, mode in _all_read_cases() if mode.id in CHANGED_TOOL_MODE_IDS]
    assert sorted(declared) == sorted(CHANGED_TOOL_MODE_IDS), (
        "the cases this file runs are not exactly the matrix rows"
    )
    assert len(set(declared)) == len(declared), "a mode id is declared twice"
    print("changed tools computed from the baseline:", sorted(changed))

    # Controls (i): the matrix minus RT-7 must report RT-7 and nothing else.
    without_rt7 = {tool: tuple(mode for mode in modes if mode.id != "RT-7")
                   for tool, modes in CHANGED_TOOL_READ_MODES.items()}
    assert _inventory_gaps(
        matrix=without_rt7, pinned_ids=CHANGED_TOOL_MODE_IDS, no_cli=CHANGED_TOOLS_WITHOUT_A_CLI,
        excluded=CHANGED_TOOL_EXCLUDED_FLAGS, changed=changed, tools_dir=TOOLS_DIR, cwd=root,
    ) == ["missing-mode:RT-7"]

    # Controls (ii) and (iii): a synthetic repository whose tool gained a subcommand;
    # and, beside it, a synthetic help naming a flag no matrix argv uses.
    synthetic = _synthetic_inventory_repo(tmp_path)
    synthetic_tools = synthetic / "tools"
    synthetic_matrix = {"synth.py": (_Mode("SY-1", ("a",), (0,)), _Mode("SY-2", ("b",), (0,)))}
    synthetic_changed = _tools_changed_since(synthetic, _git_output(synthetic, "rev-parse", "HEAD"),
                                             synthetic_tools)
    assert synthetic_changed == {"synth.py"}, "the synthetic tool must be a changed tool"
    assert _inventory_gaps(
        matrix=synthetic_matrix, pinned_ids=("SY-1", "SY-2"), no_cli=(), excluded={},
        changed=synthetic_changed, tools_dir=synthetic_tools, cwd=root,
    ) == ["unlisted-subcommand:synth.py:c"]
    (synthetic_tools / "synth.py").write_text(
        "import argparse\n\n"
        "if __name__ == \"__main__\":\n"
        "    parser = argparse.ArgumentParser(prog=\"synth.py\")\n"
        "    parser.add_argument(\"--extra-read\", action=\"store_true\")\n"
        "    sub = parser.add_subparsers(dest=\"verb\", required=True)\n"
        "    for name in (\"a\", \"b\"):\n"
        "        sub.add_parser(name)\n"
        "    parser.parse_args()\n", encoding="utf-8")
    assert _inventory_gaps(
        matrix=synthetic_matrix, pinned_ids=("SY-1", "SY-2"), no_cli=(), excluded={},
        changed=synthetic_changed, tools_dir=synthetic_tools, cwd=root,
    ) == ["unused-flag:synth.py:--extra-read"]
    # The parser shapes the first controls do not reach, each with its exact id:
    # a tool with exactly one subcommand, a flag with digits and an underscore, and a
    # command named only as an option's value (not selected by the argv).
    def gaps_for(matrix, ids, subcommands=(), flags=()):
        _write_synthetic_tool(synthetic_tools / "synth.py", subcommands, flags)
        return _inventory_gaps(
            matrix={"synth.py": matrix}, pinned_ids=ids, no_cli=(), excluded={},
            changed=synthetic_changed, tools_dir=synthetic_tools, cwd=root)

    assert gaps_for((_Mode("SY-1", ("x",), (0,)),), ("SY-1",), subcommands=("only",)) == [
        "unlisted-subcommand:synth.py:only"]
    assert gaps_for((_Mode("SY-1", ("a",), (0,)), _Mode("SY-2", ("b",), (0,))), ("SY-1", "SY-2"),
                    subcommands=("a", "b"), flags=("--extra_read2",)) == [
        "unused-flag:synth.py:--extra_read2"]
    assert gaps_for((_Mode("SY-1", ("a",), (0,)), _Mode("SY-2", ("b",), (0,)),
                     _Mode("SY-3", ("a", "--opt", "c"), (0,))), ("SY-1", "SY-2", "SY-3"),
                    subcommands=("a", "b", "c")) == ["unlisted-subcommand:synth.py:c"]
    # ...and the same tools are clean when every shape is declared.
    assert gaps_for((_Mode("SY-1", ("only",), (0,)),), ("SY-1",), subcommands=("only",)) == []
    assert gaps_for((_Mode("SY-1", ("a", "--extra_read2"), (0,)),), ("SY-1",),
                    subcommands=("a",), flags=("--extra_read2",)) == []
    # A positional whose metavar is a braced name is not a subcommand.
    _write_synthetic_tool(synthetic_tools / "synth.py", (), (), metavar="{path}")
    assert _inventory_gaps(
        matrix={"synth.py": (_Mode("SY-1", ("x",), (0,)),)}, pinned_ids=("SY-1",), no_cli=(),
        excluded={}, changed=synthetic_changed, tools_dir=synthetic_tools, cwd=root) == []
    _write_synthetic_tool(synthetic_tools / "synth.py", ("a", "b"), ("--extra-read",))

    # An exclusion is accepted only with a reason.
    assert _inventory_gaps(
        matrix=synthetic_matrix, pinned_ids=("SY-1", "SY-2"), no_cli=(),
        excluded={("synth.py", "--extra-read"): ""},
        changed=synthetic_changed, tools_dir=synthetic_tools, cwd=root,
    ) == ["exclusion-without-reason:synth.py:--extra-read"]
    # A pinned tool that is not changed is a stale pin; a changed tool nothing pins is reported.
    assert "stale-pin:synth.py" in _inventory_gaps(
        matrix=synthetic_matrix, pinned_ids=("SY-1", "SY-2"), no_cli=(), excluded={},
        changed=set(), tools_dir=synthetic_tools, cwd=root)
    assert "unclassified:synth.py" in _inventory_gaps(
        matrix={}, pinned_ids=(), no_cli=(), excluded={},
        changed={"synth.py"}, tools_dir=synthetic_tools, cwd=root)

    # Every matrix row, against the fixture.
    cases = [(tool, mode) for tool, modes in CHANGED_TOOL_READ_MODES.items() for mode in modes]
    _run_cases_plain(cases, root, facts)
    for tool, mode in cases:
        done, report = _run_audited_case(tmp_path, tool, mode, facts, root)
        violations = _audit_violations(report["events"], mode.id)
        assert not violations, (
            f"{tool} {mode.id}: write events observed by the audit runner: {violations}"
        )
        assert report["exit"] in mode.exits, f"{tool} {mode.id}: audited exit {report['exit']}"
        for entry, reason in AUDIT_WRITE_OPEN_ALLOWLIST.items():
            if any(event[0] == "open" and event[1] == entry and _is_write_open(event[2], event[3])
                   for event in report["events"]):
                print(f"{tool} {mode.id}: allowlisted write open {entry} ({reason})")
        print(f"{tool} {mode.id}: child argv recorded:", _child_argv_recorded(report["events"]))


_EXIT_PATH_TOOLS = {
    "returns": "import sys\nif __name__ == \"__main__\":\n    print(\"returned\")\n",
    "exits": "import sys\nif __name__ == \"__main__\":\n    raise SystemExit(2)\n",
    "raises": "if __name__ == \"__main__\":\n    raise RuntimeError(\"raised\")\n",
}


def test_each_new_read_case_detects_rewrite_and_creation_mutants(tmp_path):
    """The negative controls, EXECUTED for every new case.

    For each read case the audit runner runs the case's tool through
    `runpy.run_path(..., run_name="__main__")` with the case argv and cwd, and
    injects, inside a `finally:` clause, (a) a rewrite of an existing fixture file
    and (b) the creation of a new one. The snapshot must show each; an audit-only
    case, which reads outside the root, instead gets a write-mode open of a scratch
    path outside the fixture, which the audit runner must report while the
    snapshot cannot. The mutation case count equals the read case count.

    Then the runner is checked on its own: injection happens on a normal return,
    on a `SystemExit` and on an exception; a planted create-then-remove inside the
    fixture is reported by the audit runner while the snapshot difference is
    empty; a SIMULATED bind (a raised audit event) and a SIMULATED listen (a call
    of the wrapped method on a placeholder, whose delegation `TypeError` the plant
    catches) are both reported, with no socket created; and every watched audit
    event is confirmed by a plant. The words of the claim: no write observed."""
    root, facts = _build_read_fixture(tmp_path / "fixture")
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    target = root / "observations.jsonl"
    created = root / "created-by-the-control.json"
    cases = _all_read_cases()
    ran = 0
    paths_taken: set[str] = set()

    for tool, mode in cases:
        label = f"{tool} {mode.id}"
        argv = _expand(mode.argv, facts)
        tool_path = TOOLS_DIR / tool
        original = target.read_bytes()

        # The clean run: nothing injected, nothing observed.
        before = _snapshot(root)
        _, clean = _run_audited_case(tmp_path, tool, mode, facts, root)
        assert not _audit_violations(clean["events"], mode.id), f"{label}: clean run observed writes"
        assert not _differences(before, _snapshot(root)), f"{label}: clean run changed the fixture"
        paths_taken.add(clean["path"])

        if mode.scope == SCOPE_AUDIT_ONLY:
            outside = outside_dir / f"{mode.id}.txt"
            _, mutant = _run_audited(tmp_path, tool_path, argv, root, inject="outside",
                                     outside=str(outside))
            assert any(violation.startswith("open for writing") and str(outside) in violation
                       for violation in _audit_violations(mutant["events"])), (
                f"{label}: the audit runner missed a write outside the fixture"
            )
            assert not _differences(before, _snapshot(root)), (
                f"{label}: the snapshot cannot see a write outside the root, and must not claim to"
            )
            assert outside.is_file()
            outside.unlink()
        else:
            _, rewritten = _run_audited(tmp_path, tool_path, argv, root, inject="rewrite",
                                        target=str(target))
            assert _differences(before, _snapshot(root)) == ["observations.jsonl"], (
                f"{label}: the snapshot missed a rewrite injected after the tool ran"
            )
            assert any("observations.jsonl" in violation and violation.startswith("open for writing")
                       for violation in _audit_violations(rewritten["events"])), (
                f"{label}: the audit runner missed the rewrite"
            )
            target.write_bytes(original)
            assert not _differences(before, _snapshot(root)), f"{label}: the control was not restored"

            _, made = _run_audited(tmp_path, tool_path, argv, root, inject="create",
                                   created=str(created))
            assert _differences(before, _snapshot(root)) == [created.name], (
                f"{label}: the snapshot missed a creation injected after the tool ran"
            )
            assert any(created.name in violation for violation in _audit_violations(made["events"])), (
                f"{label}: the audit runner missed the creation"
            )
            created.unlink()
            assert not _differences(before, _snapshot(root)), f"{label}: the control was not removed"
        ran += 1

    assert ran == len(cases), "the mutation case count must equal the read case count"
    assert ran == len({mode.id for _, mode in cases}), "a case id is run twice or not at all"
    # Every tool's `__main__` leaves through `SystemExit(run_cli(...))`, so the
    # cases themselves all take the exit path; the other two are shown below.
    assert paths_taken == {"exit"}, f"unexpected exit paths: {paths_taken}"

    # The injection happens on every exit path, shown on synthetic tools.
    taken = {}
    for name, source in _EXIT_PATH_TOOLS.items():
        synthetic = tmp_path / f"exit_path_{name}.py"
        synthetic.write_text(source, encoding="utf-8")
        before = _snapshot(root)
        _, planted = _run_audited(tmp_path, synthetic, [], root, inject="create", created=str(created))
        taken[name] = planted["path"]
        assert _differences(before, _snapshot(root)) == [created.name], (
            f"a creation injected after the tool that {name} was missed"
        )
        created.unlink()
        _, planted = _run_audited(tmp_path, synthetic, [], root, inject="rewrite", target=str(target))
        assert _differences(before, _snapshot(root)) == ["observations.jsonl"], (
            f"a rewrite injected after the tool that {name} was missed"
        )
        target.write_bytes(original)
    assert taken == {"returns": "return", "exits": "exit", "raises": "exception"}

    # The audit runner sees what the snapshot cannot: a created-then-removed file.
    synthetic = tmp_path / "exit_path_returns.py"
    before = _snapshot(root)
    _, transient = _run_audited(tmp_path, synthetic, [], root, inject="transient",
                                created=str(created))
    assert not _differences(before, _snapshot(root)), "the snapshot sees a transient file"
    reported = _audit_violations(transient["events"])
    assert any(created.name in violation and violation.startswith("open for writing")
               for violation in reported), reported
    assert any(violation.startswith("os.remove") and created.name in violation
               for violation in reported), reported

    # Simulated socket events, without a socket.
    _, simulated = _run_audited(tmp_path, synthetic, [], root, inject="bind")
    assert any(violation.startswith("socket.bind") for violation in _audit_violations(simulated["events"]))
    _, simulated = _run_audited(tmp_path, synthetic, [], root, inject="listen")
    assert [event[0] for event in simulated["events"] if event[0] != "open"] == ["listen"]
    assert _audit_violations(simulated["events"]) == ["listen object"]

    # An exit handler the tool registers runs before the runner reports, so a file
    # it creates and removes at exit is in the report (and not in the snapshot).
    handler_tool = tmp_path / "exit_handler_tool.py"
    handler_tool.write_text(
        "import atexit\nimport os\nimport sys\n\n"
        "if __name__ == \"__main__\":\n"
        "    target = sys.argv[1]\n\n"
        "    def later():\n"
        "        with open(target, \"w\", encoding=\"utf-8\") as handle:\n"
        "            handle.write(\"at exit\\n\")\n"
        "        os.remove(target)\n\n"
        "    atexit.register(later)\n", encoding="utf-8")
    before = _snapshot(root)
    _, at_exit = _run_audited(tmp_path, handler_tool, [str(created)], root)
    assert not _differences(before, _snapshot(root)), "the snapshot sees a file removed at exit"
    reported = _audit_violations(at_exit["events"])
    assert any(created.name in violation and violation.startswith("open for writing")
               for violation in reported), reported
    assert any(violation.startswith("os.remove") and created.name in violation
               for violation in reported), reported

    # The MC-2 allowance is containment on the path resolved at event time: strictly
    # inside the TEST-PRIVATE declared temporary root, and append-only on its ledger.
    ctl_root, ctl_ledger = _private_temp(tmp_path)
    real_root = os.path.realpath(ctl_root)
    real_ledger = os.path.realpath(ctl_ledger)
    victim = str(outside_dir / "victim")

    def ev(items, resolved):
        return _Ev(items, resolved=resolved)

    def mc2(events):
        return _audit_violations(events, "MC-2", root=str(ctl_root), ledger=str(ctl_ledger))

    scope = real_root + "/scope"
    assert mc2([ev(["tempfile.mkdtemp", scope], [scope]),
                ev(["open", scope + "/f", "w", 16778753], [scope + "/f"]),
                ev(["os.remove", scope + "/f", "5"], [scope + "/f"]),
                ev(["os.rmdir", scope, "None"], [scope]),
                ev(["open", str(ctl_ledger), "a", 0], [real_ledger])]) == [], (
        "work strictly inside the private root, and appending to the ledger, must be allowed"
    )
    # an event whose event-time resolved path is outside the root
    assert mc2([ev(["os.remove", victim, "None"], [victim])]) == [f"os.remove {victim} None"]
    # a path spelled inside the root that resolved outside (the resolution is the runner's, at event time)
    assert mc2([ev(["os.remove", scope + "/spelled-inside", "None"], [victim])]) == [
        f"os.remove {scope}/spelled-inside None"]
    # the root itself and its parent are never inside
    for target in (real_root, os.path.dirname(real_root)):
        assert mc2([ev(["os.rmdir", target, "None"], [target])]) != [], target
    # a name the runner could not resolve is never allowed
    assert mc2([ev(["os.remove", "victim.txt", "42"], [None])]) != []
    assert mc2([_Ev(["os.remove", "victim.txt", "42"])]) != []
    # a descriptor-relative removal resolving outside the root (a real run: a descriptor to a scratch directory)
    _, relative = _run_audited(tmp_path, synthetic, [], root, inject="fdremove",
                               scratch=str(outside_dir / "fd-plant"))
    removals = [event for event in relative["events"] if event[0] == "os.remove"]
    assert removals and os.path.isabs(removals[0][1]) and removals[0][1].endswith("fd-plant/victim.txt"), removals
    assert removals[0].resolved and removals[0].resolved[0].endswith("fd-plant/victim.txt")
    assert any(violation.startswith("os.remove") and "victim.txt" in violation
               for violation in mc2(relative["events"])), "an fd-relative removal outside the root was allowed"
    # a symlink planted INSIDE the root before the write: the write resolves outside and is a violation
    _, linked = _run_audited(tmp_path, synthetic, [], root, inject="symlink",
                             root_dir=str(ctl_root), outside=str(outside_dir))
    reported = mc2(linked["events"])
    assert any(violation.startswith("open for writing") and "link/escaped.txt" in violation
               or "escaped.txt" in violation for violation in reported), reported
    assert not any(violation.startswith("os.symlink") for violation in reported), (
        "creating the link inside the root is itself inside the root"
    )
    (ctl_root / "link").unlink()
    (outside_dir / "escaped.txt").unlink()
    # `open` has no `dir_fd` in its audit event: cwd inside the root, a descriptor to a
    # directory OUTSIDE it, and `os.open(name, O_WRONLY|O_CREAT, dir_fd=fd)` must be a
    # violation (the wrapper resolves the descriptor; a bare relative name never passes).
    _, dirfd = _run_audited(tmp_path, synthetic, [], root, inject="dirfdopen",
                            root_dir=str(ctl_root), outside=str(outside_dir))
    opened = [event for event in dirfd["events"] if event[0] == "open" and event[1].endswith("-dirfd.txt")]
    assert [event.resolved[0] for event in opened] == [
        os.path.join(os.path.realpath(outside_dir), "escaped-dirfd.txt"),
        os.path.join(real_root, "inside-dirfd.txt")], opened
    reported = mc2(dirfd["events"])
    assert any(violation.startswith("open for writing") and "escaped-dirfd.txt" in violation
               for violation in reported), reported
    assert not any("inside-dirfd.txt" in violation for violation in reported), (
        "a descriptor-relative open that resolves inside the root is allowed"
    )
    assert mc2([ev(["open", "relative.txt", "", os.O_WRONLY | os.O_CREAT], [None])]) != [], (
        "a relative name nobody resolved is never allowed"
    )
    # `open(name, opener=...)` emits its `open` event BEFORE the opener's `os.open`:
    # a legitimate relative write inside the root through an opener is allowed (the
    # event is judged by the descriptor-resolved path), the revision-5 escape (an
    # opener whose descriptor is outside the root) is still a violation, and a plain
    # relative `open` is judged by the cwd at event time.
    _, relopen = _run_audited(tmp_path, synthetic, [], root, inject="relopen",
                              root_dir=str(ctl_root), outside=str(outside_dir))
    real_outside = os.path.realpath(outside_dir)

    def opens_of(name):
        return [event for event in relopen["events"] if event[0] == "open" and event[1] == name]

    for name in ("plain-inside.txt", "opener-inside.txt", "io-opener-inside.txt"):
        assert opens_of(name) and all(
            event.resolved == [os.path.join(real_root, name)] for event in opens_of(name)), (
            name, [(list(event), event.resolved) for event in opens_of(name)])
    for name in ("opener-inside.txt", "io-opener-inside.txt", "opener-escaped.txt"):
        assert len(opens_of(name)) >= 2, "the event before the opener's os.open is among them"
    assert opens_of("opener-escaped.txt") and all(
        event.resolved == [os.path.join(real_outside, "opener-escaped.txt")]
        for event in opens_of("opener-escaped.txt")), opens_of("opener-escaped.txt")
    assert [event.resolved for event in opens_of("plain-outside.txt")] == [
        [os.path.join(real_outside, "plain-outside.txt")]]
    reported = mc2(relopen["events"])
    assert not any("-inside.txt" in violation for violation in reported), reported
    for name in ("opener-escaped.txt", "plain-outside.txt"):
        assert any(violation.startswith("open for writing") and name in violation
                   for violation in reported), (name, reported)
    for name in ("plain-inside.txt", "opener-inside.txt", "io-opener-inside.txt"):
        (ctl_root / name).unlink()
    for name in ("opener-escaped.txt", "plain-outside.txt"):
        (outside_dir / name).unlink()
    # The deferred event is resolved only from the descriptor the opener RETURNS:
    # an opener whose `os.open` raises leaves it unresolved (a violation), and one
    # that opens an in-root name but returns a descriptor to an outside file is a
    # violation (the event resolves to the outside file).
    wrong_target = outside_dir / "wrong-target.txt"
    wrong_target.write_text("", encoding="utf-8")
    _, openerfd = _run_audited(tmp_path, synthetic, [], root, inject="openerfd",
                               root_dir=str(ctl_root), outside=str(outside_dir),
                               wrong_target=str(wrong_target))
    raised = [event for event in openerfd["events"] if event[0] == "open" and event[1] == "opener-raises.txt"]
    assert raised and raised[0].resolved == [None] and raised[0][2] == "w", raised
    wrong = [event for event in openerfd["events"] if event[0] == "open" and event[1] == "wrong-inside.txt"]
    assert [event.resolved for event in wrong] == [
        [os.path.join(real_outside, "wrong-target.txt")], [os.path.join(real_root, "wrong-inside.txt")]], wrong
    reported = mc2(openerfd["events"])
    assert any("opener-raises.txt" in violation and "mode 'w'" in violation for violation in reported), reported
    assert [violation for violation in reported if "wrong-inside.txt" in violation] == [
        "open for writing: wrong-inside.txt (mode 'w', flags %d)" % wrong[0][3]], reported
    for path in (ctl_root / "wrong-inside.txt", wrong_target):
        path.unlink()
    assert not (ctl_root / "opener-raises.txt").exists()
    # The same for an ABSOLUTE name: the opener, not the argument, decides what is
    # opened. Benign (the opener returns that same file) is allowed; an opener that
    # returns an outside file resolves the event there and is a violation.
    wrong_target.write_text("", encoding="utf-8")
    _, absopen = _run_audited(tmp_path, synthetic, [], root, inject="absopener",
                              root_dir=str(ctl_root), outside=str(outside_dir),
                              wrong_target=str(wrong_target))
    benign = [event for event in absopen["events"] if event[0] == "open" and event[1].endswith("abs-benign.txt")]
    assert len(benign) == 2 and all(
        event.resolved == [os.path.join(real_root, "abs-benign.txt")] for event in benign), benign
    wrong = [event for event in absopen["events"] if event[0] == "open" and event[1].endswith("abs-wrong.txt")]
    assert [event.resolved for event in wrong] == [
        [os.path.join(real_outside, "wrong-target.txt")], [os.path.join(real_root, "abs-wrong.txt")]], wrong
    reported = mc2(absopen["events"])
    assert not any("abs-benign.txt" in violation for violation in reported), reported
    assert len([violation for violation in reported if "abs-wrong.txt" in violation]) == 1, reported
    for path in (ctl_root / "abs-benign.txt", ctl_root / "abs-wrong.txt", wrong_target):
        path.unlink()
    # The wrapper keeps `os.open`'s directory-descriptor capability visible: the
    # run saw the same answer the unaudited interpreter gives, at start and at exit.
    assert relopen["open_supports_dir_fd"] == [os.open in os.supports_dir_fd] * 2, (
        relopen["open_supports_dir_fd"])
    (outside_dir / "escaped-dirfd.txt").unlink()
    (ctl_root / "inside-dirfd.txt").unlink()
    # A hard link whose SOURCE is a symlink inside the root pointing outside gives an
    # outside inode an in-root name: the link is a violation (the write through the
    # in-root name resolves inside the root and is not independently detectable by
    # path; it is covered by the violation at the link).
    (outside_dir / "target.txt").write_text("outside target\n", encoding="utf-8")
    _, chained = _run_audited(tmp_path, synthetic, [], root, inject="linkchain",
                              root_dir=str(ctl_root), outside=str(outside_dir))
    reported = mc2(chained["events"])
    assert any(violation.startswith("os.link") and "/sl" in violation for violation in reported), reported
    assert not any(violation.startswith("os.symlink") for violation in reported)
    assert not any(path.name in ("sl", "hard") for path in ctl_root.iterdir()), "the plant removed both names"
    (outside_dir / "target.txt").unlink()
    # the ledger is append-only
    for mode, flags in (("w", 16778753), ("a+", 0), ("r+", 0)):
        assert mc2([ev(["open", str(ctl_ledger), mode, flags], [real_ledger])]) != [], mode
    assert mc2([ev(["open", str(ctl_ledger), "", os.O_WRONLY | os.O_CREAT], [real_ledger])]) != []
    assert mc2([ev(["open", str(ctl_ledger), "", os.O_WRONLY | os.O_APPEND | os.O_TRUNC], [real_ledger])]) != []
    assert mc2([ev(["open", str(ctl_ledger), "", os.O_WRONLY | os.O_APPEND | os.O_CREAT], [real_ledger])]) == []
    assert mc2([ev(["os.remove", str(ctl_ledger), "None"], [real_ledger])]) != [], "the ledger is never removed"
    # a scope left behind in the root fails the post-condition
    leaver = tmp_path / "leaves_a_scope.py"
    leaver.write_text(
        "import os\n\nif __name__ == \"__main__\":\n"
        "    os.mkdir(os.path.join(os.environ[\"RP_TEMP_ROOT\"], \"left-behind\"))\n", encoding="utf-8")
    left_root, left_ledger = _private_temp(tmp_path)
    _, left = _run_audited(tmp_path, leaver, [], root, temp=(left_root, left_ledger))
    assert _audit_violations(left["events"], "MC-2") == [], "the creation itself is inside the root"
    with pytest.raises(AssertionError, match="left-behind"):
        _check_private_temp_after(left_root, left_ledger, b"")
    (left_root / "left-behind").rmdir()
    _check_private_temp_after(left_root, left_ledger, b"")

    # Every watched event is confirmed by a plant, in a scratch directory outside the fixture.
    _, planted = _run_audited(tmp_path, synthetic, [], root, inject="events",
                              scratch=str(outside_dir / "plant"))
    seen = {event[0] for event in planted["events"]}
    assert {"os.remove", "os.rename", "os.mkdir", "os.rmdir", "shutil.rmtree", "tempfile.mkstemp",
            "tempfile.mkdtemp", "os.truncate", "os.symlink", "os.link", "shutil.copyfile"} <= seen, seen
    assert any(event[0] == "open" and _is_write_open(event[2], event[3]) for event in planted["events"])
    assert not (outside_dir / "plant").exists(), "the plant removes what it made"
    print("audit events confirmed on this interpreter:", sorted(seen))
