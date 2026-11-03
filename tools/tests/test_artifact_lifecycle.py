"""Small offline fixtures that discriminate each lifecycle safety rule."""

import ast
import hashlib
import inspect
import json
import os
import shutil
import subprocess
import threading
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest

import artifact_lifecycle as al
import sterile
from errors import IntegrityError

NOW = 1_800_000_000
DAY = 86_400
CACHE_RULE = {"glob": "*", "class": "CACHE", "regenerable_from": "recipe"}
SCRATCH_RULE = {"glob": "*", "class": "SCRATCH", "retention_days": 0}
FIRMLINK_PREFIX = "/System/Volumes/Data"
REAL_LAST_CHANGE = al._last_change


def _modified(metadata):
    """Age by mtime alone: a fixture cannot set a file's ctime into the past."""
    return metadata.st_mtime


def _no_repository(path, *arguments):
    return SimpleNamespace(answered=True, ok=False, value="")


def _workspace_reader(tracked=(), private=()):
    def read(path):
        return SimpleNamespace(
            tracked_product=list(tracked), ignored_private=list(private),
            safe_generated=[], unknown=[],
        )
    return read


@pytest.fixture
def inspect_report(monkeypatch):
    """Inject offline readers without bypassing gitread in production."""
    monkeypatch.setattr(al.time, "time", partial(float, NOW))
    monkeypatch.setattr(al, "_last_change", _modified)
    return partial(al.report, git_reader=_no_repository, workspace_reader=_workspace_reader())


def _fixture(tmp_path, names=("old",), rules=None):
    root = tmp_path / "root"
    root.mkdir()
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"old data")
        os.utime(path, (NOW - 3 * DAY,) * 2)
    document = {
        "roots": [{"path": str(root), "owner": "rp", "walk": True}],
        "rules": [dict(CACHE_RULE)] if rules is None else rules,
        "protect": [], "references": [], "evidence_indices": [],
    }
    return document, root


def _old(path, data=b"old data"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (NOW - 3 * DAY,) * 2)
    return path


def _paths(result):
    return {proposal["path"] for proposal in result["proposals"]}


def test_existing_json_report_matches_preallocation_fixture(
    tmp_path, inspect_report, monkeypatch,
):
    """All pre-existing JSON keys and values match a pre-change fixture report."""
    document, root = _fixture(tmp_path, names=())
    _old(root / "one.bin", b"old data")
    _old(root / "two.bin", b"other data")
    monkeypatch.setattr(al, "_disk_status", lambda *args: {
        "representative_root": str(root), "status": "OK", "free": 100,
        "free_percent": 50,
    })
    result = json.loads(json.dumps(inspect_report(document, no_git=True, dedup_min_bytes=1)))
    for summary in result["roots"]:
        for key in ("allocated", "allocated_quality", "top_level_allocated"):
            summary.pop(key)
    result["disk_status"] = {"<device>": next(iter(result["disk_status"].values()))}
    canonical = json.dumps(result, sort_keys=True, separators=(",", ":"))
    canonical = canonical.replace(str(root), "<root>")
    assert hashlib.sha256(canonical.encode()).hexdigest() == (
        "dd1737d217f123b17a616ed1ce2739d43941ea359e69cf6b035cc0bf723dac64"
    )


def _reasons(result, path):
    return next(item["reasons"] for item in result["protections"] if item["path"] == str(path))


def _git_reader(
    root, status="", available=True, unpushed="", push_known=True, common_known=True,
    ignored="", ignored_known=True,
):
    def read(path, *arguments):
        repository = root if Path(path).is_relative_to(root) else None
        if repository is None:
            return _no_repository(path, *arguments)
        if arguments == ("rev-parse", "--show-toplevel"):
            return SimpleNamespace(answered=True, ok=True, value=str(root))
        if arguments[0] == "status":
            return SimpleNamespace(answered=available, ok=available, value=status)
        if arguments[0] == "rev-list":
            return SimpleNamespace(answered=push_known, ok=push_known, value=unpushed)
        if arguments[0] == "ls-files":
            assert arguments == ("ls-files", "--others", "--ignored", "--exclude-standard", "-z")
            return SimpleNamespace(answered=ignored_known, ok=ignored_known, value=ignored)
        assert arguments == ("rev-parse", "--git-common-dir")
        return SimpleNamespace(answered=common_known, ok=common_known, value=str(root / ".git"))
    return read


def _evidence(tmp_path, retention, evidence_name="evidence"):
    """An index kept apart from its evidence directory, which sits in the walked root."""
    document, root = _fixture(tmp_path, names=())
    payload = b"retained record"
    digest = hashlib.sha256(payload).hexdigest()
    reference = f"sha256-{digest}-record.txt"
    artifact = root / evidence_name / reference
    _old(artifact, payload)
    index = tmp_path / "index.json"
    index.write_text(json.dumps({
        "candidate": {"base_sha": "a" * 40, "head_sha": "b" * 40, "tree_digest": "c" * 64},
        "entries": [{"reference": reference, "description": "record", "retention": retention}],
    }))
    document["evidence_indices"] = [{"index": str(index), "evidence_dir": str(artifact.parent)}]
    return document, root, artifact


def _case_insensitive(path):
    swapped = Path(str(path).replace(path.name, path.name.swapcase()))
    if swapped == path or not swapped.exists():
        pytest.skip("the temporary filesystem is case-sensitive")
    return swapped


def _firmlink_alias(path):
    alias = Path(FIRMLINK_PREFIX + str(path))
    if not alias.exists():
        pytest.skip("this system has no firmlink alias for the temporary directory")
    return alias


def test_declared_protection_wins_over_cache_rule(tmp_path, inspect_report):
    """An old, otherwise eligible file stays pinned."""
    document, root = _fixture(tmp_path)
    document["protect"] = [str(root / "old")]
    result = inspect_report(document)
    assert not result["proposals"]
    assert "declared protected path" in _reasons(result, root / "old")


def test_declared_directory_protects_deep_descendants(tmp_path, inspect_report):
    """Protection is carried down the walk, not only to the first level."""
    document, root = _fixture(tmp_path, names=("pinned/one/two/old",))
    document["protect"] = [str(root / "pinned")]
    assert not inspect_report(document)["proposals"]


def test_root_inside_protected_tree_is_protected(tmp_path, inspect_report):
    """A walked root below a protect path inherits the protection of its ancestor."""
    document, root = _fixture(tmp_path)
    document["protect"] = [str(tmp_path)]
    assert not inspect_report(document)["proposals"]


def test_hardlink_to_protected_file_is_protected(tmp_path, inspect_report):
    """Identity, not spelling: another name for a protected inode is protected."""
    document, root = _fixture(tmp_path, names=("pinned.bin",))
    os.link(root / "pinned.bin", root / "alias.bin")
    document["protect"] = [str(root / "pinned.bin")]
    assert not inspect_report(document)["proposals"]


def test_case_variant_protect_path_protects(tmp_path, inspect_report):
    """A protect path spelled in another case still names the pinned directory."""
    document, root = _fixture(tmp_path, names=("pinned/old",))
    document["protect"] = [str(_case_insensitive(root / "pinned"))]
    assert not inspect_report(document)["proposals"]


def test_recent_modification_is_protected(tmp_path, inspect_report):
    """A recent file remains protected even with zero scratch retention."""
    document, root = _fixture(tmp_path, rules=[dict(SCRATCH_RULE)])
    os.utime(root / "old", (NOW - DAY + 1,) * 2)
    result = inspect_report(document)
    assert not result["proposals"]
    assert al.RECENT_REASON in _reasons(result, root / "old")


def test_exactly_24_hours_is_outside_recent_window(tmp_path, inspect_report):
    """The automatic window uses the stated strict boundary."""
    document, root = _fixture(tmp_path)
    os.utime(root / "old", (NOW - DAY,) * 2)
    assert _paths(inspect_report(document)) == {str(root / "old")}


def test_recent_ctime_protects_a_file_with_an_old_mtime(tmp_path, monkeypatch):
    """A rename or chmod moves ctime only; recency is the later of the two."""
    document, root = _fixture(tmp_path)
    os.utime(root / "old", (1_000_000_000,) * 2)
    changed = os.stat(root / "old").st_ctime
    monkeypatch.setattr(al, "_last_change", REAL_LAST_CHANGE)
    run = partial(al.report, git_reader=_no_repository, workspace_reader=_workspace_reader())
    monkeypatch.setattr(al.time, "time", partial(float, changed + 3600))
    result = run(document)
    assert not result["proposals"]
    assert al.RECENT_REASON in _reasons(result, root / "old")
    monkeypatch.setattr(al.time, "time", partial(float, changed + DAY + 1))
    assert _paths(run(document)) == {str(root / "old")}


def test_symlink_target_reachable_from_protect_is_protected(tmp_path, inspect_report):
    """Protecting a live install also protects its external link target."""
    document, root = _fixture(tmp_path)
    pin = tmp_path / "pin"
    pin.mkdir()
    (pin / "link").symlink_to(root / "old")
    document["protect"] = [str(pin)]
    result = inspect_report(document)
    assert not result["proposals"]
    assert any("symlink target" in reason for reason in _reasons(result, root / "old"))


def test_direct_protected_symlink_protects_target(tmp_path, inspect_report):
    """A directly declared link retains its reason after path resolution."""
    document, root = _fixture(tmp_path)
    link = tmp_path / "pin"
    link.symlink_to(root / "old")
    document["protect"] = [str(link)]
    result = inspect_report(document)
    assert not result["proposals"]
    assert any("symlink target" in reason for reason in _reasons(result, root / "old"))


def test_symlink_chain_through_two_directories_is_followed(tmp_path, inspect_report):
    """A link in a linked directory is reachable too, however many hops away."""
    document, root = _fixture(tmp_path, names=("release/app", "cache/model"))
    (root / "release" / "model").symlink_to(root / "cache" / "model")
    install = tmp_path / "install"
    install.mkdir()
    (install / "app").symlink_to(root / "release", target_is_directory=True)
    document["protect"] = [str(install)]
    assert not inspect_report(document)["proposals"]


def test_symlink_loop_in_protect_tree_terminates(tmp_path, inspect_report):
    """Visited identities end a loop instead of following it forever."""
    document, root = _fixture(tmp_path)
    pin = tmp_path / "pin"
    pin.mkdir()
    (pin / "loop").symlink_to(pin)
    (pin / "self").symlink_to(pin / "self")
    document["protect"] = [str(pin)]
    assert _paths(inspect_report(document, max_entries=100)) == {str(root / "old")}


def test_protect_scan_never_enters_walk_false_root(tmp_path, inspect_report, monkeypatch):
    """Following links from a protect path stops at another owner's boundary."""
    document, root = _fixture(tmp_path, names=("other/hidden",))
    opaque = root / "other"
    document["roots"].append({"path": str(opaque), "owner": "shared", "walk": False})
    pin = tmp_path / "pin"
    pin.mkdir()
    (pin / "link").symlink_to(opaque, target_is_directory=True)
    (pin / "nested").mkdir()
    (pin / "nested" / "link").symlink_to(opaque / "hidden")
    document["protect"] = [str(pin), str(opaque)]
    real_scandir = os.scandir

    def spy(path):
        assert not os.path.samefile(path, opaque)
        return real_scandir(path)

    monkeypatch.setattr(al.os, "scandir", spy)
    assert not inspect_report(document)["proposals"]


def test_protect_scan_is_bounded_by_max_entries(tmp_path, inspect_report):
    """A protect tree larger than the cap is a refusal, not a silent cut."""
    document, root = _fixture(tmp_path)
    pin = tmp_path / "pin"
    for name in ("a", "b", "c"):
        _old(pin / name)
    document["protect"] = [str(pin)]
    with pytest.raises(IntegrityError, match="max-entries"):
        inspect_report(document, max_entries=2)


def test_unreadable_protect_tree_is_a_refusal(tmp_path, inspect_report, monkeypatch):
    """A protect directory that cannot be read cannot be shown to hold no links."""
    document, root = _fixture(tmp_path)
    pin = tmp_path / "pin"
    pin.mkdir()
    document["protect"] = [str(pin)]
    real_scandir = os.scandir

    def spy(path):
        if os.path.samefile(path, pin):
            raise PermissionError("denied")
        return real_scandir(path)

    monkeypatch.setattr(al.os, "scandir", spy)
    with pytest.raises(IntegrityError, match="cannot read protected tree"):
        inspect_report(document)


def test_missing_protect_path_is_refused(tmp_path, inspect_report):
    """A misspelled protect path must not silently protect nothing."""
    document, root = _fixture(tmp_path)
    document["protect"] = [str(root / "typo")]
    with pytest.raises(IntegrityError, match="protect path"):
        inspect_report(document)


def test_dirty_repository_is_protected(tmp_path, inspect_report):
    """Uncommitted tracked changes suppress otherwise eligible proposals."""
    document, root = _fixture(tmp_path)
    result = inspect_report(document, git_reader=_git_reader(root, " M tracked"))
    assert not result["proposals"]
    assert al.DIRTY_REASON in _reasons(result, root / "old")


def test_untracked_repository_is_protected(tmp_path, inspect_report):
    """Untracked changes have the same protection as tracked changes."""
    document, root = _fixture(tmp_path)
    result = inspect_report(document, git_reader=_git_reader(root, "?? untracked"))
    assert not result["proposals"]
    assert al.DIRTY_REASON in _reasons(result, root / "old")


def test_unavailable_git_status_fails_closed(tmp_path, inspect_report):
    """Failure to ask Git cannot certify a repository as clean."""
    document, root = _fixture(tmp_path)
    result = inspect_report(document, git_reader=_git_reader(root, available=False))
    assert not result["proposals"]
    assert al.DIRTY_REASON in _reasons(result, root / "old")


def test_unavailable_repository_probe_with_marker_fails_closed(tmp_path, inspect_report):
    """A visible repository marker survives an unavailable probe."""
    document, root = _fixture(tmp_path)
    (root / ".git").mkdir()
    assert not inspect_report(document)["proposals"]


@pytest.mark.parametrize("marker", ["git-directory", "git-file", "bare"])
def test_no_git_mode_protects_repository_shapes_without_calling_git_or_subprocess(
    tmp_path, monkeypatch, marker,
):
    """No-git mode inventories repository-shaped trees while every process boundary raises."""
    document, root = _fixture(tmp_path, names=("large.bin",))
    if marker == "git-directory":
        (root / ".git").mkdir()
    elif marker == "git-file":
        (root / ".git").write_text("gitdir: elsewhere")
    else:
        (root / "HEAD").write_text("ref: refs/heads/main")
        (root / "objects").mkdir()
        (root / "refs").mkdir()

    def forbidden(*args, **kwargs):
        raise AssertionError("no-git mode crossed a Git/process boundary")

    for module in (al.gitread, sterile):
        for name, value in vars(module).items():
            if not name.startswith("_") and inspect.isfunction(value) and value.__module__ == module.__name__:
                monkeypatch.setattr(module, name, forbidden)
    monkeypatch.setattr(al.workspace_report, "classify_workspace", forbidden)
    for name in ("Popen", "run", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, forbidden)
    result = al.report(document, no_git=True, git_reader=forbidden, workspace_reader=forbidden)
    assert not result["proposals"]
    assert result["roots"][0]["size"] > 0
    assert al.NO_GIT_REASON in _reasons(result, root / "large.bin")
    assert any(item["path"] == str(root) and item["class"] == "REPOSITORY" for item in result["largest_protected_items"])


def test_no_git_mode_finds_repository_ancestor_of_walked_root(tmp_path, inspect_report):
    """A declared subdirectory stays protected when its repository root is an ancestor."""
    document, root = _fixture(tmp_path, names=("checkout/nested/large.bin",))
    checkout = root / "checkout"
    (checkout / ".git").mkdir()
    document["roots"][0]["path"] = str(checkout / "nested")
    result = al.report(document, no_git=True)
    assert result["roots"][0]["size"] > 0
    assert not result["proposals"]
    assert al.NO_GIT_REASON in _reasons(result, checkout / "nested" / "large.bin")


def test_ranked_reclaimable_and_folder_totals(tmp_path, inspect_report):
    """Candidates have closed recommendations and rank by recoverable bytes."""
    document, root = _fixture(tmp_path, names=("cache/small", "cache/large", "other/medium"))
    (root / "cache" / "small").write_bytes(b"1")
    (root / "cache" / "large").write_bytes(b"123456")
    (root / "other" / "medium").write_bytes(b"123")
    for path in root.rglob("*"):
        if path.is_file():
            os.utime(path, (NOW - 3 * DAY,) * 2)
    result = inspect_report(document)
    ranked = result["ranked_reclaimable"]
    assert [item["recoverable_bytes"] for item in ranked] == [6, 3, 1]
    assert {item["recommendation"] for item in ranked} == {"PROPOSE_DELETE_AFTER_HITL"}
    assert all({"path", "size", "owner", "class", "reason", "dependencies", "risk", "reversibility", "recommendation"} <= set(item) for item in ranked)
    folders = {item["folder"]: item["recoverable_bytes"] for item in result["ranked_reclaimable_by_folder"]}
    assert folders == {str(root / "cache"): 7, str(root / "other"): 3}


def test_unpushed_commits_protect_a_clean_repository(tmp_path, inspect_report):
    """Commits no remote has are the only copy, so the whole repository stays."""
    document, root = _fixture(tmp_path)
    result = inspect_report(document, git_reader=_git_reader(root, unpushed="abc123"))
    assert not result["proposals"]
    assert al.UNPUSHED_REASON in _reasons(result, root / "old")


def test_unavailable_push_state_fails_closed(tmp_path, inspect_report):
    """Not being able to ask about unpushed commits is not an answer of none."""
    document, root = _fixture(tmp_path)
    result = inspect_report(document, git_reader=_git_reader(root, push_known=False))
    assert not result["proposals"]
    assert al.UNPUSHED_REASON in _reasons(result, root / "old")


def test_unpushed_probe_asks_gitread_for_unpublished_branch_commits(tmp_path, inspect_report):
    """The question is exactly: any commit on a branch that no remote ref reaches."""
    document, root = _fixture(tmp_path)
    asked = []

    def record(path, *arguments):
        asked.append(arguments)
        return _git_reader(root)(path, *arguments)

    inspect_report(document, git_reader=record)
    assert ("rev-list", "--branches", "--not", "--remotes", "-n", "1") in asked


def test_unavailable_common_directory_fails_closed(tmp_path, inspect_report):
    """Without the common directory, shared worktrees cannot be ruled out."""
    document, root = _fixture(tmp_path)
    result = inspect_report(document, git_reader=_git_reader(root, common_known=False))
    assert not result["proposals"]
    assert al.COMMON_DIR_REASON in _reasons(result, root / "old")


def test_linked_worktree_is_protected(tmp_path, inspect_report):
    """The linked checkout marker alone wins over a clean status."""
    document, root = _fixture(tmp_path)
    (root / ".git").write_text("gitdir: metadata")
    result = inspect_report(document, git_reader=_git_reader(root))
    assert str(root / "old") not in _paths(result)
    assert al.LINKED_REASON in _reasons(result, root / "old")


def test_main_checkout_with_worktrees_is_protected(tmp_path, inspect_report):
    """A main checkout participating in worktrees is also shared state."""
    document, root = _fixture(tmp_path)
    (root / ".git" / "worktrees").mkdir(parents=True)
    result = inspect_report(document, git_reader=_git_reader(root))
    assert not result["proposals"]
    assert al.MAIN_REASON in _reasons(result, root / "old")


def test_nested_repository_protection_reaches_children(tmp_path, inspect_report):
    """A repository found below a declared root protects its descendants."""
    document, root = _fixture(tmp_path, names=("nested/old",))
    nested = root / "nested"
    (nested / ".git").mkdir()
    result = inspect_report(document, git_reader=_git_reader(nested, "?? old"))
    assert str(nested / "old") not in _paths(result)
    assert al.DIRTY_REASON in _reasons(result, nested / "old")
    assert al.DIRTY_REASON in _reasons(result, nested)


def test_git_internals_are_never_proposed(tmp_path, inspect_report):
    """Even a clean, pushed repository's .git directory is protected file by file."""
    document, root = _fixture(tmp_path, names=(".git/objects/pack/one.pack", ".git/HEAD"))
    result = inspect_report(document, git_reader=_git_reader(root))
    assert not _paths(result) & {str(root / ".git" / "HEAD")}
    assert not any(".git" in path for path in _paths(result))
    assert al.GIT_INTERNALS_REASON in _reasons(result, root / ".git/objects/pack/one.pack")


def test_tracked_files_are_protected_in_a_clean_repository(tmp_path, inspect_report):
    """Only what the workspace report does not call tracked can be a candidate."""
    document, root = _fixture(tmp_path, names=("src/app.py", "build.log"))
    (root / ".git").mkdir()
    result = inspect_report(
        document, git_reader=_git_reader(root),
        workspace_reader=_workspace_reader(tracked=["src/app.py"]),
    )
    assert _paths(result) == {str(root / "build.log")}
    assert al.TRACKED_REASON in _reasons(result, root / "src" / "app.py")


def test_ignored_private_files_are_protected_in_a_clean_repository(tmp_path, inspect_report):
    """Ignored-private paths are the project's private data, never a candidate."""
    document, root = _fixture(tmp_path, names=("notes.local", "build.log"))
    (root / ".git").mkdir()
    result = inspect_report(
        document, git_reader=_git_reader(root),
        workspace_reader=_workspace_reader(private=["notes.local"]),
    )
    assert _paths(result) == {str(root / "build.log")}
    assert al.IGNORED_PRIVATE_REASON in _reasons(result, root / "notes.local")


def test_permanent_evidence_is_protected(tmp_path, inspect_report):
    """PERMANENT protection is tested on a scanned, old, eligible artifact."""
    document, root, artifact = _evidence(tmp_path, "PERMANENT")
    result = inspect_report(document)
    assert str(artifact) not in _paths(result)
    assert "evidence retention PERMANENT" in _reasons(result, artifact)


def test_release_evidence_is_protected(tmp_path, inspect_report):
    """RELEASE retention independently excludes an otherwise eligible file."""
    document, root, artifact = _evidence(tmp_path, "RELEASE")
    result = inspect_report(document)
    assert str(artifact) not in _paths(result)
    assert "evidence retention RELEASE" in _reasons(result, artifact)


def test_transient_evidence_is_not_automatically_protected(tmp_path, inspect_report):
    """TRANSIENT retention leaves lifecycle eligibility to the matching rule."""
    document, root, artifact = _evidence(tmp_path, "TRANSIENT")
    assert str(artifact) in _paths(inspect_report(document))


def test_evidence_resolves_against_the_evidence_dir_not_the_index_folder(
    tmp_path, inspect_report,
):
    """The reference is joined to evidence_dir exactly as evidence_index joins it."""
    document, root, artifact = _evidence(tmp_path, "PERMANENT", evidence_name="deep/store")
    result = inspect_report(document)
    assert str(artifact) not in _paths(result)
    assert al.DECLARED_REASON not in _reasons(result, artifact)


def test_missing_evidence_file_is_a_refusal_not_a_phantom_protection(tmp_path, inspect_report):
    """A cited file that is absent from the evidence directory is an integrity error."""
    document, root, artifact = _evidence(tmp_path, "PERMANENT")
    artifact.parent.joinpath("elsewhere").mkdir()
    document["evidence_indices"][0]["evidence_dir"] = str(artifact.parent / "elsewhere")
    with pytest.raises(IntegrityError, match="absent from the evidence directory"):
        inspect_report(document)


def test_altered_evidence_bytes_are_a_refusal(tmp_path, inspect_report):
    """A file whose bytes are not the cited digest is not the evidence it claims to be."""
    document, root, artifact = _evidence(tmp_path, "PERMANENT")
    artifact.write_bytes(b"tampered")
    with pytest.raises(IntegrityError, match="not the report that was cited"):
        inspect_report(document)


def test_unreadable_evidence_index_is_a_refusal(tmp_path, inspect_report):
    """An index that cannot be parsed protects nothing, so it refuses."""
    document, root, artifact = _evidence(tmp_path, "PERMANENT")
    Path(document["evidence_indices"][0]["index"]).write_text("{")
    with pytest.raises(IntegrityError, match="cannot parse evidence index"):
        inspect_report(document)


def test_evidence_inside_walk_false_root_is_refused(tmp_path, inspect_report):
    """Another owner's tree is not read, not even for an index."""
    document, root, artifact = _evidence(tmp_path, "PERMANENT")
    document["roots"].append({"path": str(artifact.parent), "owner": "shared", "walk": False})
    with pytest.raises(IntegrityError, match="walk:false"):
        inspect_report(document)


def test_scratch_older_than_retention_is_proposed(tmp_path, inspect_report):
    """The proposal carries the matched rule, age and retention."""
    document, root = _fixture(
        tmp_path, rules=[{"glob": "*", "class": "SCRATCH", "retention_days": 2}],
    )
    proposal = inspect_report(document)["proposals"][0]
    assert proposal["path"] == str(root / "old")
    assert proposal["size"] == len(b"old data")
    assert proposal["owner"] == "rp"
    assert proposal["class"] == "SCRATCH"
    assert "rule *" in proposal["reason"]
    assert proposal["reason"].count("age") == 1
    assert "age 3.0 days" in proposal["reason"]
    assert "retention 2 days" in proposal["reason"]


def test_scratch_younger_than_retention_is_not_proposed(tmp_path, inspect_report):
    """Age alone is insufficient until the declared retention expires."""
    document, root = _fixture(
        tmp_path, rules=[{"glob": "*", "class": "SCRATCH", "retention_days": 4}],
    )
    assert not inspect_report(document)["proposals"]


def test_scratch_equal_to_retention_is_not_proposed(tmp_path, inspect_report):
    """Older than retention is a strict comparison."""
    document, root = _fixture(
        tmp_path, rules=[{"glob": "*", "class": "SCRATCH", "retention_days": 3}],
    )
    assert not inspect_report(document)["proposals"]


def test_scratch_without_retention_days_is_refused(tmp_path):
    """Scratch with no stated retention has no age at which it expires."""
    document, root = _fixture(tmp_path, rules=[{"glob": "*", "class": "SCRATCH"}])
    with pytest.raises(IntegrityError, match="retention_days"):
        al.report(document)


def test_cache_requires_regeneration_source(tmp_path, inspect_report):
    """A CACHE label alone does not establish reversibility."""
    document, root = _fixture(tmp_path, rules=[{"glob": "*", "class": "CACHE"}])
    assert not inspect_report(document)["proposals"]


def test_cache_with_regeneration_source_is_proposed(tmp_path, inspect_report):
    """A stated recipe makes an old cache file eligible."""
    document, root = _fixture(tmp_path)
    assert _paths(inspect_report(document)) == {str(root / "old")}


def _superseded(tmp_path, target="new", target_class="ACTIVE"):
    return _fixture(tmp_path, names=("old", "new"), rules=[
        {"glob": "old", "class": "SUPERSEDED", "superseded_by": target},
        {"glob": "new", "class": target_class},
    ])


def test_superseded_with_existing_current_replacement_is_proposed(tmp_path, inspect_report):
    """A valid replacement permits only the superseded entry."""
    document, root = _superseded(tmp_path)
    assert _paths(inspect_report(document)) == {str(root / "old")}


def test_superseded_without_target_is_not_proposed(tmp_path, inspect_report):
    """A superseded label needs an actual named replacement."""
    document, root = _fixture(tmp_path, rules=[{"glob": "*", "class": "SUPERSEDED"}])
    assert not inspect_report(document)["proposals"]


def test_superseded_with_missing_replacement_is_not_proposed(tmp_path, inspect_report):
    """A path string is insufficient when the replacement is missing."""
    document, root = _superseded(tmp_path, target="missing")
    assert not inspect_report(document)["proposals"]


def test_superseded_replacement_cannot_itself_be_superseded(tmp_path, inspect_report):
    """A chain of superseded entries does not prove a current replacement."""
    document, root = _superseded(tmp_path, target_class="SUPERSEDED")
    assert not inspect_report(document)["proposals"]


def test_superseded_replacement_may_be_named_by_absolute_path(tmp_path, inspect_report):
    """The replacement can be given as the entry's absolute path."""
    document, root = _superseded(tmp_path)
    document["rules"][0]["superseded_by"] = str(root / "new")
    assert _paths(inspect_report(document)) == {str(root / "old")}


def test_superseded_replacement_directory_does_not_count(tmp_path, inspect_report):
    """A directory named like the replacement is not a replacement file."""
    document, root = _fixture(tmp_path, rules=[
        {"glob": "old", "class": "SUPERSEDED", "superseded_by": "new"},
    ])
    (root / "new").mkdir()
    assert not inspect_report(document)["proposals"]


def test_superseded_replacement_symlink_does_not_count(tmp_path, inspect_report):
    """A symlink named like the replacement is not a replacement file."""
    document, root = _fixture(tmp_path, names=("old", "real"), rules=[
        {"glob": "old", "class": "SUPERSEDED", "superseded_by": "new"},
    ])
    (root / "new").symlink_to(root / "real")
    assert not inspect_report(document)["proposals"]


def test_superseded_replacement_in_another_root_does_not_count(tmp_path, inspect_report):
    """The replacement must sit in the same root as the item it replaces."""
    document, root = _fixture(tmp_path, rules=[
        {"glob": "old", "class": "SUPERSEDED", "superseded_by": "new"},
    ])
    other = tmp_path / "other"
    _old(other / "new")
    document["roots"].append({"path": str(other), "owner": "rp", "walk": True})
    assert not inspect_report(document)["proposals"]
    document["rules"][0]["superseded_by"] = str(other / "new")
    assert not inspect_report(document)["proposals"]


def test_replacement_is_not_proposed_with_its_predecessor(tmp_path, inspect_report):
    """When the replacement would also go, neither is proposed, and both are listed."""
    document, root = _fixture(tmp_path, names=("v1.md", "v2.md"), rules=[
        {"glob": "*.md", "class": "SCRATCH", "retention_days": 1},
        {"glob": "v1.md", "class": "SUPERSEDED", "superseded_by": "v2.md"},
    ])
    result = inspect_report(document)
    assert not result["proposals"]
    assert {item["path"] for item in result["withheld"]} == {
        str(root / "v1.md"), str(root / "v2.md"),
    }


def test_replacement_that_is_kept_does_not_withhold_its_predecessor(tmp_path, inspect_report):
    """Withholding applies only when the replacement itself is a proposal."""
    document, root = _superseded(tmp_path)
    result = inspect_report(document)
    assert _paths(result) == {str(root / "old")}
    assert not result["withheld"]


def _assert_never_proposed(tmp_path, inspect_report, classification):
    document, root = _fixture(tmp_path, rules=[{
        "glob": "*", "class": classification, "retention_days": 0,
        "regenerable_from": "recipe", "superseded_by": "new",
    }])
    result = inspect_report(document)
    assert result["classification_counts"] == {classification: 1}
    assert not result["proposals"]


def test_unknown_never_proposed(tmp_path, inspect_report):
    """UNKNOWN cannot become a candidate even with retention metadata."""
    _assert_never_proposed(tmp_path, inspect_report, "UNKNOWN")


def test_active_never_proposed(tmp_path, inspect_report):
    """ACTIVE cannot become a candidate even with retention metadata."""
    _assert_never_proposed(tmp_path, inspect_report, "ACTIVE")


def test_accepted_evidence_never_proposed(tmp_path, inspect_report):
    """ACCEPTED_EVIDENCE cannot become a candidate."""
    _assert_never_proposed(tmp_path, inspect_report, "ACCEPTED_EVIDENCE")


def test_package_never_proposed(tmp_path, inspect_report):
    """PACKAGE cannot become a candidate."""
    _assert_never_proposed(tmp_path, inspect_report, "PACKAGE")


def test_protected_class_never_proposed(tmp_path, inspect_report):
    """PROTECTED cannot become a candidate."""
    _assert_never_proposed(tmp_path, inspect_report, "PROTECTED")


def test_unmatched_file_defaults_to_unknown(tmp_path, inspect_report):
    """No matching rule means no deletion proposal."""
    document, root = _fixture(tmp_path, rules=[])
    result = inspect_report(document)
    assert result["classification_counts"] == {"UNKNOWN": 1}
    assert not result["proposals"]


@pytest.mark.parametrize("classification", sorted(al.NEVER_PROPOSE))
@pytest.mark.parametrize("never_first", [True, False])
def test_never_propose_class_wins_whatever_the_rule_order(
    tmp_path, inspect_report, classification, never_first,
):
    """A later, equally broad rule cannot override a never-propose class."""
    never = {"glob": "*", "class": classification}
    broad = {"glob": "*", "class": "SCRATCH", "retention_days": 0}
    document, root = _fixture(
        tmp_path, rules=[never, broad] if never_first else [broad, never],
    )
    result = inspect_report(document)
    assert not result["proposals"]
    assert result["classification_counts"] == {classification: 1}


@pytest.mark.parametrize("classification", sorted(al.NEVER_PROPOSE))
def test_never_propose_class_wins_over_a_more_specific_proposable_rule(
    tmp_path, inspect_report, classification,
):
    """Specificity only orders proposable classes: a broad PROTECTED still beats a narrow rule."""
    document, root = _fixture(tmp_path, names=("keep/one", "other"), rules=[
        {"glob": "keep/*", "class": "SCRATCH", "retention_days": 0},
        {"glob": "*", "class": classification},
    ])
    result = inspect_report(document)
    assert not result["proposals"]
    assert result["classification_counts"] == {classification: 3}


@pytest.mark.parametrize("specific_first", [True, False])
def test_most_specific_proposable_rule_wins_whatever_the_order(
    tmp_path, inspect_report, specific_first,
):
    """Among proposable classes the longest literal prefix decides, not the last rule."""
    specific = {"glob": "keep/*", "class": "UNKNOWN"}
    broad = {"glob": "*", "class": "SCRATCH", "retention_days": 0}
    document, root = _fixture(
        tmp_path, names=("keep/one", "other"),
        rules=[specific, broad] if specific_first else [broad, specific],
    )
    assert _paths(inspect_report(document)) == {str(root / "other")}


def test_equal_specificity_is_broken_by_declaration_order(tmp_path, inspect_report):
    """Two rules with the same literal prefix: the earlier declaration wins."""
    document, root = _fixture(tmp_path, rules=[
        {"glob": "o*", "class": "UNKNOWN"},
        {"glob": "o?d", "class": "SCRATCH", "retention_days": 0},
    ])
    assert not inspect_report(document)["proposals"]
    document["rules"].reverse()
    assert _paths(inspect_report(document)) == {str(root / "old")}


def test_literal_prefix_is_the_text_before_the_first_wildcard():
    """Specificity counts literal characters only."""
    assert al._specificity({"glob": "*"}) == 0
    assert al._specificity({"glob": "abc/*.bin"}) == 4
    assert al._specificity({"glob": "a[bc]d"}) == 1
    assert al._specificity({"glob": "exact"}) == 5


@pytest.mark.parametrize("owner", ["shared", "unknown", "project:another"])
def test_other_owners_never_proposed(tmp_path, inspect_report, owner):
    """Other owners remain outside both scanning and candidate eligibility."""
    document, root = _fixture(tmp_path)
    document["roots"][0].update(owner=owner, walk=False)
    result = inspect_report(document)
    assert not result["proposals"]
    assert result["entries_scanned"] == 0
    entry = {
        "owner": owner, "protected": set(), "regular": True, "class": "SCRATCH",
        "rule": {"glob": "*", "retention_days": 0}, "changed": NOW - 3 * DAY,
    }
    assert al._candidate_reason(entry, {}, NOW) == ""
    assert al._candidate_reason(dict(entry, owner="rp"), {}, NOW) != ""


def test_walk_false_root_reports_no_size_and_says_why(tmp_path, inspect_report):
    """A directory's own inode size is not a measurement of its contents."""
    document, root = _fixture(tmp_path, names=("hidden/big",))
    document["roots"][0]["walk"] = False
    result = inspect_report(document)
    summary = result["roots"][0]
    assert summary["size"] is None
    assert summary["allocated"] is None
    assert summary["allocated_quality"] is None
    assert summary["top_level_allocated"] == {}
    assert summary["reason"] == "not measured (other owner)"
    assert summary["walk"] is False


def test_walk_false_never_entered_scandir_spy(tmp_path, inspect_report, monkeypatch):
    """Even RP-owned walk:false roots are opaque."""
    document, root = _fixture(tmp_path, names=("hidden/old",))
    document["roots"][0]["walk"] = False
    real_scandir = os.scandir
    calls = []

    def spy(path):
        calls.append(Path(path))
        assert not Path(path).is_relative_to(root)
        return real_scandir(path)

    monkeypatch.setattr(al.os, "scandir", spy)
    result = inspect_report(document)
    assert not calls
    assert result["roots"][0]["walk"] is False
    assert result["entries_scanned"] == 0


def _opaque_spy(monkeypatch, opaque):
    real_scandir = os.scandir

    def spy(path):
        if isinstance(path, int):
            assert al._identity(os.fstat(path)) != al._identity(os.stat(opaque))
            return real_scandir(path)
        assert not os.path.samefile(path, opaque) and not os.path.samefile(
            os.path.dirname(os.path.realpath(path)), opaque,
        ), f"entered {path}"
        return real_scandir(path)

    monkeypatch.setattr(al.os, "scandir", spy)


def test_overlap_cannot_enter_other_owners_tree(tmp_path, inspect_report, monkeypatch):
    """A broad owned root and protect declaration cannot bypass an opaque root."""
    document, root = _fixture(tmp_path, names=("other/hidden", "old"))
    opaque = root / "other"
    document["roots"].append({"path": str(opaque), "owner": "shared", "walk": False})
    document["protect"] = [str(root)]
    _opaque_spy(monkeypatch, opaque)
    result = inspect_report(document)
    assert str(opaque / "hidden") not in _paths(result)
    assert result["entries_scanned"] == 2
    assert {"path": str(opaque), "reason": "another owner's root (walk:false)"} in (
        result["roots"][0]["skipped"]
    )


def test_case_variant_walk_false_root_is_not_entered(tmp_path, inspect_report, monkeypatch):
    """A boundary spelled in another case is still the same directory."""
    document, root = _fixture(tmp_path, names=("other/hidden", "old"))
    variant = _case_insensitive(root / "other")
    document["roots"].append({"path": str(variant), "owner": "shared", "walk": False})
    _opaque_spy(monkeypatch, root / "other")
    assert _paths(inspect_report(document)) == {str(root / "old")}


def test_firmlink_alias_walked_root_does_not_bypass_a_boundary(
    tmp_path, inspect_report, monkeypatch,
):
    """Walking through the Data-volume alias still stops at the other owner's tree."""
    document, root = _fixture(tmp_path, names=("other/hidden", "old"))
    alias = _firmlink_alias(root)
    document["roots"][0]["path"] = str(alias)
    document["roots"].append({"path": str(root / "other"), "owner": "shared", "walk": False})
    _opaque_spy(monkeypatch, root / "other")
    assert _paths(inspect_report(document)) == {str(alias / "old")}


def test_symlink_directories_are_not_entered(tmp_path, inspect_report, monkeypatch):
    """Traversal never follows a symlink into an undeclared tree."""
    document, root = _fixture(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "hidden").write_text("private")
    (root / "link").symlink_to(outside, target_is_directory=True)
    real_scandir = os.scandir

    def spy(path):
        if isinstance(path, int):
            assert al._identity(os.fstat(path)) != al._identity(os.stat(outside))
        else:
            assert Path(path) != outside and Path(path) != root / "link"
        return real_scandir(path)

    monkeypatch.setattr(al.os, "scandir", spy)
    assert inspect_report(document)["entries_scanned"] == 2


def test_directory_swap_to_outside_symlink_is_not_entered(
    tmp_path, inspect_report, monkeypatch,
):
    """A swapped child directory cannot redirect descent outside the root."""
    document, root = _fixture(tmp_path, names=("sub/same", "inside"))
    outside = tmp_path / "outside"
    sub = root / "sub"
    expected_size = sub.stat().st_size + (root / "inside").stat().st_size
    real_open = os.open
    swapped = False

    def swap(path, flags, *args, **kwargs):
        nonlocal swapped
        if path == "sub" and kwargs.get("dir_fd") is not None and not swapped:
            swapped = True
            sub.rename(outside)
            sub.symlink_to(outside, target_is_directory=True)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(al.os, "open", swap)
    result = inspect_report(document, dedup_min_bytes=1)
    assert swapped
    assert result["roots"][0]["allocated_quality"] == "LOWER_BOUND"
    assert [error["path"] for error in result["errors"]] == [str(sub)]
    assert result["roots"][0]["size"] == expected_size
    assert str(sub / "same") not in [
        path for group in result["dedup_groups"] for path in group["paths"]
    ]


def test_directory_swap_to_different_inode_is_not_entered(
    tmp_path, inspect_report, monkeypatch,
):
    """A regular directory swap is detected by the recorded inode comparison."""
    document, root = _fixture(tmp_path, names=("sub/inside",))
    replacement = tmp_path / "replacement"
    _old(replacement / "outside")
    sub = root / "sub"
    real_open = os.open
    swapped = False

    def swap(path, flags, *args, **kwargs):
        nonlocal swapped
        if path == "sub" and kwargs.get("dir_fd") is not None and not swapped:
            swapped = True
            sub.rename(tmp_path / "moved")
            replacement.rename(sub)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(al.os, "open", swap)
    result = inspect_report(document)
    assert swapped
    assert result["roots"][0]["allocated_quality"] == "LOWER_BOUND"
    assert [error["path"] for error in result["errors"]] == [str(sub)]
    assert str(sub / "outside") not in _paths(result)


@pytest.mark.parametrize("replacement", ["symlink", "directory"])
def test_root_swap_after_resolution_is_not_entered(
    tmp_path, inspect_report, monkeypatch, replacement,
):
    """The root's recorded identity must still name the opened directory."""
    document, root = _fixture(tmp_path, names=("original",))
    outside = tmp_path / "outside"
    if replacement == "directory":
        outside.mkdir()
        _old(outside / "outside_file")
    real_open = os.open
    real_walk = al._Walker.walk
    captured_entries = []
    swapped = False

    def swap(path, flags, *args, **kwargs):
        nonlocal swapped
        if path == str(root) and not swapped:
            swapped = True
            if replacement == "symlink":
                root.rename(outside)
                root.symlink_to(outside, target_is_directory=True)
            else:
                root.rename(tmp_path / "moved")
                outside.rename(root)
        return real_open(path, flags, *args, **kwargs)

    def capture(self, resolved_root):
        summary = real_walk(self, resolved_root)
        captured_entries.extend(self.entries)
        return summary

    monkeypatch.setattr(al.os, "open", swap)
    monkeypatch.setattr(al._Walker, "walk", capture)
    result = inspect_report(document, dedup_min_bytes=1)
    assert swapped
    assert result["roots"][0]["allocated_quality"] == "LOWER_BOUND"
    assert result["roots"][0]["size"] == 0
    assert result["entries_scanned"] == 0
    assert [error["path"] for error in result["errors"]] == [str(root)]
    assert captured_entries == []
    assert result["dedup_groups"] == []
    assert result["proposals"] == []
    assert str(outside) not in json.dumps(result)


def test_failed_root_open_is_recorded_and_lowers_quality(
    tmp_path, inspect_report, monkeypatch,
):
    document, root = _fixture(tmp_path)
    real_open = os.open

    def fail_root(path, flags, *args, **kwargs):
        if path == str(root):
            raise PermissionError("root open denied")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(al.os, "open", fail_root)
    result = inspect_report(document)
    assert result["roots"][0]["allocated_quality"] == "LOWER_BOUND"
    assert result["roots"][0]["size"] == 0
    assert result["entries_scanned"] == 0
    assert [error["path"] for error in result["errors"]] == [str(root)]
    assert "root open denied" in result["errors"][0]["error"]


def test_symlinks_are_never_proposed(tmp_path, inspect_report):
    """A link is not an artifact; only regular files qualify."""
    document, root = _fixture(tmp_path, names=("real",))
    (root / "link").symlink_to(root / "real")
    os.utime(root / "link", (NOW - 3 * DAY,) * 2, follow_symlinks=False)
    assert _paths(inspect_report(document)) == {str(root / "real")}


def test_different_filesystem_is_not_entered(tmp_path, inspect_report, monkeypatch):
    """A directory with another device number is measured without descent."""
    document, root = _fixture(tmp_path, names=("mount/hidden",))
    real_scandir = os.scandir

    class Entry:
        """Proxy one directory entry to simulate a mount without privileges."""

        def __init__(self, entry):
            self.entry = entry
            self.name = entry.name
            self.path = entry.path

        def stat(self, **options):
            metadata = self.entry.stat(**options)
            fields = {
                name: getattr(metadata, name) for name in dir(metadata)
                if name.startswith("st_")
            }
            fields["st_dev"] += 1
            return SimpleNamespace(**fields)

    class Scan:
        """Context manager preserving scandir's close boundary."""

        def __enter__(self):
            self.scan = real_scandir(root)
            return (Entry(entry) for entry in self.scan)

        def __exit__(self, *exception):
            self.scan.close()

    def spy(path):
        assert al._identity(os.fstat(path)) == al._identity(os.stat(root))
        return Scan()

    monkeypatch.setattr(al.os, "scandir", spy)
    result = inspect_report(document)
    assert result["entries_scanned"] == 1
    assert not result["proposals"]
    assert al.FILESYSTEM_REASON in _reasons(result, root / "mount")


def test_directory_reached_twice_is_walked_once(tmp_path, inspect_report, monkeypatch):
    """A directory seen again through another path (a bind mount) is skipped and named."""
    document, root = _fixture(tmp_path, names=("sub/old",))
    real_scandir = os.scandir

    class Twice:
        """Yield every directory entry of the root twice."""

        def __enter__(self):
            self.scan = real_scandir(root)
            entries = list(self.scan)
            return [entry for entry in entries for _ in range(2 if entry.is_dir() else 1)]

        def __exit__(self, *exception):
            self.scan.close()

    def spy(path):
        same_root = (
            al._identity(os.fstat(path)) == al._identity(os.stat(root))
            if isinstance(path, int) else Path(path) == root
        )
        return Twice() if same_root else real_scandir(path)

    monkeypatch.setattr(al.os, "scandir", spy)
    result = inspect_report(document)
    assert result["classification_counts"] == {"CACHE": 2}
    assert _paths(result) == {str(root / "sub" / "old")}
    assert result["roots"][0]["skipped"] == [
        {"path": str(root / "sub"), "reason": "already walked through another path"},
    ]


def test_dedup_groups_by_size_and_streamed_sha256(tmp_path, inspect_report):
    """Equal lengths with different bytes do not form duplicate groups."""
    document, root = _fixture(tmp_path, names=("first", "second", "different", "short"))
    (root / "different").write_bytes(b"new data")
    (root / "short").write_bytes(b"x")
    result = inspect_report(document, dedup_min_bytes=2)
    assert result["dedup_groups"] == [{
        "size_each": 8, "sha256": hashlib.sha256(b"old data").hexdigest(),
        "paths": [str(root / "first"), str(root / "second")],
        "recoverable_if_deduplicated": 8, "externally_linked": [],
    }]
    assert result["hashing"]["hashed_bytes"] == 24


def test_dedup_minimum_size_excludes_small_files(tmp_path, inspect_report):
    """The configured minimum applies before hashing."""
    document, root = _fixture(tmp_path, names=("first", "second"))
    result = inspect_report(document, dedup_min_bytes=9)
    assert not result["dedup_groups"]
    assert result["hashing"]["hashed_bytes"] == 0


def test_hash_budget_is_bounded_and_reports_unhashed_bytes(tmp_path, inspect_report):
    """The next file is not read when it would exceed the byte budget."""
    document, root = _fixture(tmp_path, names=("first", "second", "third"))
    result = inspect_report(document, dedup_min_bytes=1, hash_budget_bytes=8)
    assert result["hashing"] == {
        "hashed_bytes": 8, "not_hashed_bytes": 16, "budget_bytes": 8,
    }
    assert not result["dedup_groups"]


def test_dedup_hashes_regular_files_only(tmp_path, inspect_report, monkeypatch):
    """A symlink to a file and a FIFO are not read, so neither follows nor blocks."""
    document, root = _fixture(tmp_path, names=())
    real = _old(root / "real", b"x" * len(str(root / "real")))
    (root / "link").symlink_to(real)
    assert os.lstat(root / "link").st_size == real.stat().st_size
    os.mkfifo(root / "pipe1")
    os.mkfifo(root / "pipe2")

    def refuse(path, *arguments, **options):
        raise AssertionError(f"opened {path}")

    monkeypatch.setattr(al, "open", refuse, raising=False)
    result = inspect_report(document, dedup_min_bytes=0)
    assert not result["dedup_groups"]
    assert result["hashing"]["hashed_bytes"] == 0


def test_fifo_swapped_candidate_is_unreadable_without_blocking(
    tmp_path, inspect_report, monkeypatch,
):
    """A candidate replaced after the walk cannot stall hashing or form a group."""
    document, root = _fixture(tmp_path, names=("first", "second"))
    candidate = root / "second"
    real_deduplicate = al._deduplicate

    def swap_then_deduplicate(*args):
        candidate.unlink()
        os.mkfifo(candidate)
        return real_deduplicate(*args)

    monkeypatch.setattr(al, "_deduplicate", swap_then_deduplicate)
    outcome = {}

    def run():
        try:
            outcome["result"] = inspect_report(document, dedup_min_bytes=1)
        except BaseException as exc:
            outcome["error"] = exc

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(timeout=5)
    assert not worker.is_alive(), "hashing blocked on a swapped FIFO"
    if "error" in outcome:
        raise outcome["error"]
    result = outcome["result"]
    assert result["dedup_groups"] == []
    assert result["hashing"]["not_hashed_bytes"] == 8
    assert [item["path"] for item in result["errors"]] == [str(candidate)]


def test_hash_rejects_candidate_through_swapped_parent(
    tmp_path, inspect_report, monkeypatch,
):
    """A same-byte file reached through a swapped parent is a different inode."""
    document, root = _fixture(tmp_path, names=("first", "parent/second"))
    parent = root / "parent"
    candidate = parent / "second"
    outside = tmp_path / "outside"
    _old(outside / "second")
    assert al._identity(os.stat(candidate)) != al._identity(os.stat(outside / "second"))
    real_deduplicate = al._deduplicate

    def swap_then_deduplicate(*args):
        parent.rename(tmp_path / "moved")
        parent.symlink_to(outside, target_is_directory=True)
        return real_deduplicate(*args)

    monkeypatch.setattr(al, "_deduplicate", swap_then_deduplicate)
    result = inspect_report(document, dedup_min_bytes=1)
    assert result["hashing"]["not_hashed_bytes"] == 8
    assert result["hashing"]["hashed_bytes"] == 8
    assert any(error["path"] == str(candidate) for error in result["errors"])
    assert result["dedup_groups"] == []
    assert str(outside / "second") not in json.dumps(result)


def test_hash_rejects_fifo_even_with_matching_recorded_identity(tmp_path):
    """The inode check alone does not turn a FIFO into a hashable file."""
    candidate = tmp_path / "pipe"
    os.mkfifo(candidate)
    outcome = {}

    def run():
        try:
            outcome["digest"] = al._sha256_file(candidate, al._identity(os.lstat(candidate)))
        except BaseException as exc:
            outcome["error"] = exc

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(timeout=5)
    assert not worker.is_alive(), "hashing blocked on a FIFO"
    assert isinstance(outcome.get("error"), OSError)
    assert "recorded regular file" in str(outcome["error"])


def test_deep_walk_keeps_descriptors_bounded(tmp_path, inspect_report, monkeypatch):
    """Hundreds of levels finish exactly with a bounded peak fd count."""
    if not Path("/dev/fd").is_dir():
        pytest.skip("fd inventory is unavailable")
    document, root = _fixture(tmp_path, names=())
    directory = root
    for _ in range(405):
        directory = directory / "d"
        directory.mkdir()
    before = len(os.listdir("/dev/fd"))
    peak = before
    real_open = os.open

    def sample_open(path, flags, *args, **kwargs):
        nonlocal peak
        descriptor = real_open(path, flags, *args, **kwargs)
        if flags & os.O_DIRECTORY:
            peak = max(peak, len(os.listdir("/dev/fd")))
        return descriptor

    monkeypatch.setattr(al.os, "open", sample_open)
    result = inspect_report(document, no_git=True)
    after = len(os.listdir("/dev/fd"))
    assert result["roots"][0]["allocated_quality"] == "EXACT"
    assert result["entries_scanned"] == 405
    assert result["errors"] == []
    assert peak <= before + 8
    assert after == before


def test_hardlinks_are_one_entry_counted_once(tmp_path, inspect_report):
    """Two names for one inode are one file for sizes, groups and recoverable bytes."""
    document, root = _fixture(tmp_path, names=("a.bin",))
    os.link(root / "a.bin", root / "b.bin")
    allocated = os.stat(root / "a.bin").st_blocks * 512
    result = inspect_report(document, dedup_min_bytes=1)
    assert result["roots"][0]["size"] == 8
    assert not result["dedup_groups"]
    assert result["classification_counts"] == {"CACHE": 1}
    assert result["recoverable_bytes_by_risk"] == {"LOW": 8, "MEDIUM": 0, "HIGH": 0}
    assert [proposal["path"] for proposal in result["proposals"]] == [str(root / "a.bin")]
    assert result["proposals"][0]["linked_paths"] == [str(root / "b.bin")]
    if allocated == 0:
        pytest.skip("filesystem reports zero allocated blocks for an 8-byte file, so a double count is invisible")
    assert result["roots"][0]["allocated"] == allocated
    assert result["roots"][0]["top_level_allocated"] == {"a.bin": allocated}
    assert result["roots"][0]["allocated_quality"] == "EXACT"


def test_hardlink_across_two_roots_is_counted_once(tmp_path, inspect_report):
    """The inode identity map spans walked roots for both byte measures."""
    document, root = _fixture(tmp_path, names=("a.bin",))
    other = tmp_path / "other"
    other.mkdir()
    os.link(root / "a.bin", other / "b.bin")
    document["roots"].append({"path": str(other), "owner": "rp", "walk": True})
    result = inspect_report(document)
    summaries = result["roots"]
    allocated = os.stat(root / "a.bin").st_blocks * 512
    assert sum(item["size"] for item in summaries) == 8
    assert sum(item["allocated"] for item in summaries) == allocated


def test_sparse_file_reports_allocated_bytes_separately(tmp_path, inspect_report):
    """A large sparse logical size does not inflate the allocation measurement."""
    document, root = _fixture(tmp_path, names=())
    path = root / "sparse.bin"
    with path.open("wb") as stream:
        stream.truncate(50 * 1024 * 1024)
        stream.seek(0)
        stream.write(b"x")
    os.utime(path, (NOW - 3 * DAY,) * 2)
    allocated = os.stat(path).st_blocks * 512
    if allocated >= 1024 * 1024:
        pytest.skip("filesystem did not preserve the sparse file (allocated at least 1 MiB)")
    result = inspect_report(document)
    summary = result["roots"][0]
    assert summary["size"] == 50 * 1024 * 1024
    assert summary["allocated"] == allocated
    assert summary["allocated"] < 1024 * 1024
    assert summary["top_level_allocated"] == {"sparse.bin": summary["allocated"]}
    assert summary["allocated_quality"] == "EXACT"
    rendered = al._render(result)
    assert (
        f"  {root}: logical {summary['size']} bytes; "
        f"allocated {summary['allocated']} bytes (EXACT)"
    ) in rendered.splitlines()
    assert (
        f"    sparse.bin: logical {summary['size']} bytes; "
        f"allocated {summary['top_level_allocated']['sparse.bin']} bytes"
    ) in rendered.splitlines()
    assert "Ranking and classification use logical size; allocated bytes are informational." in rendered


def test_missing_st_blocks_is_unknown_and_lower_bound(tmp_path, inspect_report, monkeypatch):
    """An absent block count is never treated as a measured zero."""
    document, root = _fixture(tmp_path, names=("known", "unknown"))
    original = al._Walker._visit
    walkers = []

    def visit(self, child, relative, inherited, repository, identities):
        walkers.append(self)
        if child.name == "unknown":
            metadata = child.stat(follow_symlinks=False)
            fields = (
                "st_dev", "st_ino", "st_mode", "st_size", "st_mtime", "st_ctime",
                "st_nlink",
            )
            without_blocks = SimpleNamespace(**{
                field: getattr(metadata, field) for field in fields
            })
            child = SimpleNamespace(
                name=child.name, path=child.path,
                stat=lambda **kwargs: without_blocks,
            )
        return original(self, child, relative, inherited, repository, identities)

    monkeypatch.setattr(al._Walker, "_visit", visit)
    result = inspect_report(document)
    summary = result["roots"][0]
    entries = {entry["relative"]: entry for entry in walkers[0].entries}
    assert entries["unknown"]["allocated"] == "UNKNOWN"
    assert entries["known"]["allocated"] == os.stat(root / "known").st_blocks * 512
    assert summary["allocated"] == entries["known"]["allocated"]
    assert summary["allocated_quality"] == "LOWER_BOUND"
    assert summary["top_level_allocated"]["unknown"] == 0
    assert (
        f"    unknown: logical {summary['top_level']['unknown']} bytes; "
        "allocated 0 bytes (lower bound)"
    ) in al._render(result).splitlines()


def test_hardlink_with_a_never_propose_name_protects_every_name(tmp_path, inspect_report):
    """If any name of the inode is ACTIVE, no name of it is proposed."""
    document, root = _fixture(tmp_path, names=("a.bin",), rules=[
        {"glob": "b.bin", "class": "ACTIVE"}, dict(CACHE_RULE),
    ])
    os.link(root / "a.bin", root / "b.bin")
    assert not inspect_report(document)["proposals"]


def test_hardlink_protection_of_either_name_covers_both(tmp_path, inspect_report):
    """A protected tree holding one name protects the inode seen through another."""
    document, root = _fixture(tmp_path, names=("pinned/a.bin",))
    os.link(root / "pinned" / "a.bin", root / "z.bin")
    document["protect"] = [str(root / "pinned")]
    assert not inspect_report(document)["proposals"]


def test_duplicate_protected_evidence_never_proposed(tmp_path, inspect_report):
    """Neither retained evidence nor an eligible identical copy is proposed."""
    document, root, artifact = _evidence(tmp_path, "PERMANENT")
    duplicate = root / "duplicate"
    duplicate.write_bytes(artifact.read_bytes())
    os.utime(duplicate, (NOW - 3 * DAY,) * 2)
    result = inspect_report(document, dedup_min_bytes=1)
    assert len(result["dedup_groups"]) == 1
    assert set(result["dedup_groups"][0]["paths"]) == {str(artifact), str(duplicate)}
    assert not _paths(result) & {str(artifact), str(duplicate)}
    assert al.DUPLICATE_REASON in _reasons(result, duplicate)


def test_duplicate_status_cannot_promote_active_copy(tmp_path, inspect_report):
    """Dedup membership does not override a never-propose class."""
    document, root = _fixture(tmp_path, names=("old", "active"))
    document["rules"].append({"glob": "active", "class": "ACTIVE"})
    result = inspect_report(document, dedup_min_bytes=1)
    assert len(result["dedup_groups"]) == 1
    assert _paths(result) == {str(root / "old")}


def _reference(tmp_path, text, name="ledger.txt"):
    reference = tmp_path / name
    reference.write_text(text)
    return reference


def test_dependencies_record_each_reference_and_line(tmp_path, inspect_report):
    """Basenames match with their line numbers, across every reference file."""
    document, root = _fixture(tmp_path)
    ledger = _reference(tmp_path, f"none\n{root / 'old'}\n(old)\nolder old.json\n")
    checkpoint = _reference(tmp_path, "old\n", "checkpoint.txt")
    document["references"] = [str(ledger), str(checkpoint)]
    dependencies = inspect_report(document)["proposals"][0]["dependencies"]
    assert dependencies == [
        {"file": str(ledger), "line": 2}, {"file": str(ledger), "line": 3},
        {"file": str(checkpoint), "line": 1},
    ]


@pytest.mark.parametrize("line", [
    "Keep artifact.bin.", "artifact.bin, then more", "(artifact.bin)", "`artifact.bin`",
    "see ./artifact.bin", "end of file: artifact.bin",
])
def test_basename_followed_or_wrapped_by_punctuation_is_a_dependency(
    tmp_path, inspect_report, line,
):
    """A sentence period, comma, parenthesis or backtick ends a name."""
    document, root = _fixture(tmp_path, names=("artifact.bin",))
    document["references"] = [str(_reference(tmp_path, line + "\n"))]
    proposal = inspect_report(document)["proposals"][0]
    assert proposal["risk"] == "MEDIUM"
    assert proposal["dependencies"][0]["line"] == 1


@pytest.mark.parametrize("line", [
    "artifact.bin.bak", "my-artifact.bin", "artifact.bins", "x.artifact.bin", "artifact.bin.1",
])
def test_basename_inside_a_longer_name_is_not_a_dependency(tmp_path, inspect_report, line):
    """The boundary still rejects a longer name that merely contains the basename."""
    document, root = _fixture(tmp_path, names=("artifact.bin",))
    document["references"] = [str(_reference(tmp_path, line + "\n"))]
    proposal = inspect_report(document)["proposals"][0]
    assert proposal["dependencies"] == []
    assert proposal["risk"] == "LOW"


def test_missing_reference_file_is_a_refusal(tmp_path, inspect_report):
    """A reference that cannot be read must not leave every risk reading LOW."""
    document, root = _fixture(tmp_path)
    document["references"] = [str(tmp_path / "typo.md")]
    with pytest.raises(IntegrityError, match="cannot read reference"):
        inspect_report(document)


def test_unreadable_reference_is_a_refusal(tmp_path, inspect_report):
    """A reference that is not a readable file is a refusal too."""
    document, root = _fixture(tmp_path)
    document["references"] = [str(tmp_path)]
    with pytest.raises(IntegrityError, match="cannot read reference"):
        inspect_report(document)


def test_reference_inside_walk_false_root_is_refused(tmp_path, inspect_report):
    """Another owner's tree is not read for references either."""
    document, root = _fixture(tmp_path, names=("other/ledger.txt",))
    document["roots"].append({"path": str(root / "other"), "owner": "shared", "walk": False})
    document["references"] = [str(root / "other" / "ledger.txt")]
    with pytest.raises(IntegrityError, match="walk:false"):
        inspect_report(document)


def test_dependency_search_covers_only_proposals(tmp_path, inspect_report, monkeypatch):
    """Entries that are not candidates are never searched for."""
    document, root = _fixture(tmp_path, names=("old", "kept"))
    document["rules"].append({"glob": "kept", "class": "ACTIVE"})
    searched = []
    real = al._dependencies

    def spy(references, entries):
        searched.extend(entry["path"] for entry in entries)
        return real(references, entries)

    monkeypatch.setattr(al, "_dependencies", spy)
    inspect_report(document)
    assert searched == [str(root / "old")]


def test_replacement_lookup_never_scans_the_entries():
    """The lookup is a keyed read, so a superseded item costs no more than one get."""
    class NoScan(dict):
        def __iter__(self):
            raise AssertionError("scanned the entries")

        def values(self):
            raise AssertionError("scanned the entries")

    entry = {"root": "/r", "rule": {"superseded_by": "new"}}
    target = {"root": "/r", "regular": True}
    assert al._replacement(entry, NoScan({("/r", "new"): target})) is target
    assert al._replacement(entry, NoScan()) is None


def test_low_risk_for_unreferenced_cache(tmp_path, inspect_report):
    """An unreferenced regenerable file has LOW risk and weighted totals."""
    document, root = _fixture(tmp_path)
    result = inspect_report(document)
    assert result["proposals"][0]["risk"] == "LOW"
    assert result["recoverable_bytes_by_risk"] == {"LOW": 8, "MEDIUM": 0, "HIGH": 0}


def test_low_risk_for_unreferenced_superseded(tmp_path, inspect_report):
    """A current replacement gives an unreferenced superseded file LOW risk."""
    document, root = _superseded(tmp_path)
    assert inspect_report(document)["proposals"][0]["risk"] == "LOW"


def test_medium_risk_for_referenced_candidate(tmp_path, inspect_report):
    """References take precedence over otherwise LOW cache risk."""
    document, root = _fixture(tmp_path)
    document["references"] = [str(_reference(tmp_path, "old\n", "reference.txt"))]
    result = inspect_report(document)
    assert result["proposals"][0]["risk"] == "MEDIUM"
    assert result["recoverable_bytes_by_risk"]["MEDIUM"] == 8


def test_high_risk_for_unreferenced_scratch(tmp_path, inspect_report):
    """Eligible scratch has HIGH risk without a recovery source."""
    document, root = _fixture(tmp_path, rules=[dict(SCRATCH_RULE)])
    result = inspect_report(document)
    assert result["proposals"][0]["risk"] == "HIGH"
    assert result["recoverable_bytes_by_risk"]["HIGH"] == 8


def test_irreversible_proposal_is_high_even_when_referenced(tmp_path, inspect_report):
    """Being cited makes an irreversible deletion no safer, so it is never MEDIUM."""
    document, root = _fixture(tmp_path, rules=[dict(SCRATCH_RULE)])
    document["references"] = [str(_reference(tmp_path, "old\n"))]
    proposal = inspect_report(document)["proposals"][0]
    assert proposal["dependencies"]
    assert proposal["reversibility"] == "irreversible"
    assert proposal["risk"] == "HIGH"


def test_regenerable_reversibility_names_source(tmp_path, inspect_report):
    """A cache proposal identifies the declared regeneration source."""
    document, root = _fixture(tmp_path)
    assert inspect_report(document)["proposals"][0]["reversibility"] == "regenerable from recipe"


def test_superseded_reversibility_hashes_replacement(tmp_path, inspect_report):
    """The replacement digest is the actual streamed SHA-256 of its bytes."""
    document, root = _superseded(tmp_path)
    digest = hashlib.sha256((root / "new").read_bytes()).hexdigest()
    assert inspect_report(document)["proposals"][0]["reversibility"] == (
        f"superseded by new (sha256 {digest})"
    )


def test_superseded_replacement_is_hashed_once_across_dedup_and_proposal(
    tmp_path, inspect_report, monkeypatch,
):
    """The digest dedup computed is the one the proposal reports."""
    document, root = _superseded(tmp_path)
    (root / "new").write_bytes(b"new data")
    os.utime(root / "new", (NOW - 3 * DAY,) * 2)
    hashed = []
    real = al._sha256_file

    def spy(path, identity):
        hashed.append(Path(path).name)
        return real(path, identity)

    monkeypatch.setattr(al, "_sha256_file", spy)
    proposal = inspect_report(document, dedup_min_bytes=1)["proposals"][0]
    assert sorted(hashed) == ["new", "old"]
    assert hashlib.sha256(b"new data").hexdigest() in proposal["reversibility"]


def test_superseded_replacement_beyond_the_hash_budget_is_high_risk(tmp_path, inspect_report):
    """A recovery copy nobody could verify is not a LOW-risk reversibility claim."""
    document, root = _superseded(tmp_path)
    result = inspect_report(document, hash_budget_bytes=0)
    proposal = result["proposals"][0]
    assert "sha256 unavailable" in proposal["reversibility"]
    assert proposal["risk"] == "HIGH"
    assert result["hashing"]["not_hashed_bytes"] == 8


def test_scratch_reversibility_is_irreversible(tmp_path, inspect_report):
    """Scratch proposals do not imply an unstated recovery route."""
    document, root = _fixture(tmp_path, rules=[dict(SCRATCH_RULE)])
    assert inspect_report(document)["proposals"][0]["reversibility"] == "irreversible"


def test_proposals_are_sorted_by_path(tmp_path, inspect_report):
    """Output order does not depend on directory enumeration order."""
    document, root = _fixture(tmp_path, names=("b", "a/z", "a/y"))
    paths = [proposal["path"] for proposal in inspect_report(document)["proposals"]]
    assert paths == [str(root / "a" / "y"), str(root / "a" / "z"), str(root / "b")]


def _disk(tmp_path, inspect_report, monkeypatch, free, **thresholds):
    document, root = _fixture(tmp_path)

    def usage(path):
        return shutil._ntuple_diskusage(100, 100 - free, free)

    monkeypatch.setattr(al.shutil, "disk_usage", usage)
    result = inspect_report(document, **thresholds)
    return next(iter(result["disk_status"].values()))["status"]


def test_warn_threshold_by_percentage(tmp_path, inspect_report, monkeypatch):
    """WARN percentage is independent of the byte threshold."""
    assert _disk(
        tmp_path, inspect_report, monkeypatch, 9,
        warn_percent=10, warn_bytes=0, critical_percent=5, critical_bytes=0,
    ) == "WARN"


def test_warn_threshold_by_bytes(tmp_path, inspect_report, monkeypatch):
    """WARN bytes is independent of the percentage threshold."""
    assert _disk(
        tmp_path, inspect_report, monkeypatch, 30,
        warn_percent=10, warn_bytes=40, critical_percent=5, critical_bytes=20,
    ) == "WARN"


def test_critical_threshold_by_percentage(tmp_path, inspect_report, monkeypatch):
    """CRITICAL percentage takes precedence over WARN."""
    assert _disk(
        tmp_path, inspect_report, monkeypatch, 4,
        warn_percent=10, warn_bytes=0, critical_percent=5, critical_bytes=0,
    ) == "CRITICAL"


def test_critical_threshold_by_bytes(tmp_path, inspect_report, monkeypatch):
    """CRITICAL bytes works even with healthy percentage free."""
    assert _disk(
        tmp_path, inspect_report, monkeypatch, 30,
        warn_percent=10, warn_bytes=50, critical_percent=5, critical_bytes=40,
    ) == "CRITICAL"


def test_threshold_equality_is_not_below(tmp_path, inspect_report, monkeypatch):
    """Free space equal to the threshold is healthy."""
    assert _disk(
        tmp_path, inspect_report, monkeypatch, 10,
        warn_percent=10, warn_bytes=10, critical_percent=5, critical_bytes=5,
    ) == "OK"


def test_default_thresholds_are_the_declared_values():
    """Defaults preserve both percentage and GiB limits from the contract."""
    assert (al.DEFAULT_WARN_PERCENT, al.DEFAULT_WARN_BYTES) == (10, 50 * 1024 ** 3)
    assert (al.DEFAULT_CRITICAL_PERCENT, al.DEFAULT_CRITICAL_BYTES) == (5, 20 * 1024 ** 3)


def test_truncation_is_explicit_and_bounded(tmp_path, inspect_report):
    """A cap that omits an entry reports truncation and the exact scan count."""
    document, root = _fixture(tmp_path, names=("first", "second", "third"))
    result = inspect_report(document, max_entries=2)
    assert result["truncated"] is True
    assert result["entries_scanned"] == 2
    assert len(result["proposals"]) == 2
    assert result["truncated_roots"] == [str(root)]
    assert result["roots"][0]["reason"] == al.TRUNCATED_REASON
    assert result["roots"][0]["allocated_quality"] == "LOWER_BOUND"
    assert any(
        line.startswith(f"  {root}: logical ") and "(LOWER_BOUND)" in line
        for line in al._render(result).splitlines()
    )


def test_exact_entry_cap_without_omission_is_not_truncated(tmp_path, inspect_report):
    """Reaching the cap is not itself proof that an entry was omitted."""
    document, root = _fixture(tmp_path, names=("first", "second"))
    result = inspect_report(document, max_entries=2)
    assert result["truncated"] is False
    assert result["truncated_roots"] == []
    assert result["roots"][0]["allocated_quality"] == "EXACT"


def _two_filesystems(monkeypatch):
    """Make the second declared root report a different device."""
    real = al._resolve_roots

    def resolve(document):
        roots = real(document)
        roots[1].device += 1
        return roots

    monkeypatch.setattr(al, "_resolve_roots", resolve)


def _usage_by_root(monkeypatch, critical_marker):
    def usage(path):
        if critical_marker in str(path):
            return shutil._ntuple_diskusage(100, 99, 1)
        return shutil._ntuple_diskusage(100, 10, 90)

    monkeypatch.setattr(al.shutil, "disk_usage", usage)


def test_every_roots_disk_is_measured_before_a_truncated_walk(
    tmp_path, inspect_report, monkeypatch,
):
    """A cap reached in the first root cannot hide a full filesystem behind it."""
    document, root = _fixture(tmp_path, names=("a", "b", "c"))
    other = tmp_path / "second-fs"
    other.mkdir()
    document["roots"].append({"path": str(other), "owner": "rp", "walk": True})
    _two_filesystems(monkeypatch)
    _usage_by_root(monkeypatch, "second-fs")
    result = inspect_report(document, max_entries=2, warn_bytes=0, critical_bytes=0)
    assert result["truncated"] is True
    assert sorted(item["status"] for item in result["disk_status"].values()) == [
        "CRITICAL", "OK",
    ]


def test_roots_not_reached_by_a_truncated_walk_are_listed_as_unscanned(
    tmp_path, inspect_report, monkeypatch,
):
    """The report names the roots a cap cut off, with no size for them."""
    document, root = _fixture(tmp_path, names=("a", "b", "c"))
    other = tmp_path / "second"
    other.mkdir()
    document["roots"].append({"path": str(other), "owner": "rp", "walk": True})
    result = inspect_report(document, max_entries=2)
    assert result["truncated_roots"] == [str(root)]
    assert result["unscanned_roots"] == [str(other)]
    assert result["roots"][1]["size"] is None
    assert result["roots"][1]["allocated"] is None
    assert result["roots"][1]["allocated_quality"] is None
    assert result["roots"][1]["top_level_allocated"] == {}
    assert result["roots"][1]["reason"] == al.NOT_SCANNED_REASON


def test_cli_exit_one_for_critical_disk_even_when_truncated(tmp_path, monkeypatch, capsys):
    """CRITICAL gives exit 1 whether or not the walk reached that filesystem."""
    document, root = _fixture(tmp_path, names=("a", "b", "c"))
    other = tmp_path / "second-fs"
    other.mkdir()
    document["roots"].append({"path": str(other), "owner": "shared", "walk": False})
    declaration = _declaration(tmp_path, document)
    monkeypatch.setattr(al.gitread, "probe", _no_repository)
    _two_filesystems(monkeypatch)
    _usage_by_root(monkeypatch, "second-fs")
    arguments = [
        "report", "--declarations", str(declaration), "--json", "--max-entries", "2",
        "--warn-bytes", "0", "--critical-bytes", "0",
    ]
    assert al.main(arguments) == 1
    assert json.loads(capsys.readouterr().out)["truncated"] is True


def _declaration(tmp_path, document):
    declaration = tmp_path / "declarations.json"
    declaration.write_text(json.dumps(document))
    return declaration


def test_closed_top_level_schema_refuses_unknown_key(tmp_path):
    """Unknown top-level configuration cannot be silently ignored."""
    with pytest.raises(IntegrityError):
        al.declarations(_declaration(tmp_path, {"unexpected": True}))


def test_closed_root_schema_refuses_unknown_key(tmp_path):
    """Root fields have a closed schema too."""
    document, root = _fixture(tmp_path)
    document["roots"][0]["unexpected"] = True
    with pytest.raises(IntegrityError):
        al.declarations(_declaration(tmp_path, document))


def test_closed_rule_schema_refuses_unknown_key(tmp_path):
    """Unknown lifecycle rule fields are refusals."""
    document, root = _fixture(tmp_path)
    document["rules"][0]["unexpected"] = True
    with pytest.raises(IntegrityError):
        al.declarations(_declaration(tmp_path, document))


def test_closed_evidence_schema_refuses_unknown_key(tmp_path):
    """Evidence declarations are exactly {index, evidence_dir}."""
    document, root, artifact = _evidence(tmp_path, "PERMANENT")
    document["evidence_indices"][0]["unexpected"] = True
    with pytest.raises(IntegrityError):
        al.declarations(_declaration(tmp_path, document))


@pytest.mark.parametrize("field", ["index", "evidence_dir"])
def test_evidence_declaration_requires_each_field(tmp_path, field):
    """An index without its evidence directory is not resolvable, so it is refused."""
    document, root, artifact = _evidence(tmp_path, "PERMANENT")
    del document["evidence_indices"][0][field]
    with pytest.raises(IntegrityError):
        al.declarations(_declaration(tmp_path, document))


def test_evidence_declaration_as_bare_string_is_refused(tmp_path):
    """The earlier bare-path form is no longer a declaration."""
    document, root = _fixture(tmp_path)
    document["evidence_indices"] = [str(tmp_path / "index.json")]
    with pytest.raises(IntegrityError):
        al.declarations(_declaration(tmp_path, document))


@pytest.mark.parametrize("field", ["path", "owner", "walk"])
def test_root_requires_each_closed_schema_field(tmp_path, field):
    """A partial root must not receive an unsafe implicit default."""
    document, root = _fixture(tmp_path)
    del document["roots"][0][field]
    with pytest.raises(IntegrityError):
        al.declarations(_declaration(tmp_path, document))


@pytest.mark.parametrize("owner", ["shared", "unknown", "project:another"])
def test_non_rp_walk_true_is_refused(tmp_path, owner):
    """Every other owner must explicitly remain opaque."""
    document, root = _fixture(tmp_path)
    document["roots"][0]["owner"] = owner
    with pytest.raises(IntegrityError):
        al.declarations(_declaration(tmp_path, document))


@pytest.mark.parametrize("value", [-1, True, float("nan"), float("inf"), "3"])
def test_invalid_retention_refused(tmp_path, value):
    """Retention must be finite, numeric and nonnegative."""
    document, root = _fixture(tmp_path)
    document["rules"][0]["retention_days"] = value
    with pytest.raises(IntegrityError):
        al.declarations(_declaration(tmp_path, document))


@pytest.mark.parametrize("section", ["roots", "protect", "references", "evidence"])
def test_relative_paths_are_refused(tmp_path, section):
    """A path that depends on the working directory is not a safe declaration."""
    document, root, artifact = _evidence(tmp_path, "PERMANENT")
    if section == "roots":
        document["roots"][0]["path"] = "relative/root"
    elif section == "evidence":
        document["evidence_indices"][0]["evidence_dir"] = "relative/evidence"
    else:
        document[section] = ["relative/path"]
    with pytest.raises(IntegrityError, match="absolute"):
        al.declarations(_declaration(tmp_path, document))


@pytest.mark.parametrize("change", [
    {"roots": {}}, {"rules": {}}, {"protect": ["relative"]},
    {"references": [1]}, {"evidence_indices": [None]},
    {"rules": [{"glob": "*", "class": "typo"}]},
    {"rules": [{"glob": "*", "class": "CACHE", "regenerable_from": 1}]},
])
def test_bad_declaration_values_refused(tmp_path, change):
    """Closed fields also enforce their value types."""
    with pytest.raises(IntegrityError):
        al.declarations(_declaration(tmp_path, change))


def test_missing_root_is_refused(tmp_path, inspect_report):
    """A declared root that does not exist is a refusal, not an empty report."""
    document, root = _fixture(tmp_path)
    document["roots"][0]["path"] = str(tmp_path / "missing" / "deeper")
    with pytest.raises(IntegrityError, match="roots\\[0\\]"):
        inspect_report(document)


def test_walked_root_that_is_a_file_is_refused(tmp_path, inspect_report):
    """Walking needs a directory."""
    document, root = _fixture(tmp_path)
    document["roots"][0]["path"] = str(root / "old")
    with pytest.raises(IntegrityError, match="directory"):
        inspect_report(document)


def test_nested_walked_roots_are_refused(tmp_path, inspect_report):
    """One file counted under two roots would look like two copies."""
    document, root = _fixture(tmp_path, names=("sub/big",))
    document["roots"].append({"path": str(root / "sub"), "owner": "rp", "walk": True})
    with pytest.raises(IntegrityError, match="overlap"):
        inspect_report(document)


def test_aliased_walked_roots_are_refused(tmp_path, inspect_report):
    """The same directory through a symlink is the same root."""
    document, root = _fixture(tmp_path)
    (tmp_path / "alias").symlink_to(root, target_is_directory=True)
    document["roots"].append({"path": str(tmp_path / "alias"), "owner": "rp", "walk": True})
    with pytest.raises(IntegrityError, match="overlap"):
        inspect_report(document)


def test_case_variant_walked_roots_are_refused(tmp_path, inspect_report):
    """Two spellings of one directory are one root."""
    document, root = _fixture(tmp_path)
    variant = _case_insensitive(root)
    document["roots"].append({"path": str(variant), "owner": "rp", "walk": True})
    with pytest.raises(IntegrityError, match="overlap"):
        inspect_report(document)


def test_walked_root_inside_walk_false_root_is_refused(tmp_path, inspect_report):
    """Another owner's tree is not walked because a declaration nested into it."""
    document, root = _fixture(tmp_path, names=("sub/big",))
    document["roots"][0].update(walk=False, owner="shared")
    document["roots"].append({"path": str(root / "sub"), "owner": "rp", "walk": True})
    with pytest.raises(IntegrityError, match="walk:false"):
        inspect_report(document)


def test_symlink_loops_do_not_crash_the_walk(tmp_path, inspect_report):
    """A self-loop and a two-link loop are entries, not failures."""
    document, root = _fixture(tmp_path)
    (root / "self").symlink_to(root / "self")
    (root / "first").symlink_to(root / "second")
    (root / "second").symlink_to(root / "first")
    result = inspect_report(document)
    assert result["entries_scanned"] == 4
    assert _paths(result) == {str(root / "old")}
    assert not result["errors"]


def test_unreadable_directory_is_recorded_not_swallowed(tmp_path, inspect_report, monkeypatch):
    """A directory that cannot be read appears in errors; the walk continues."""
    document, root = _fixture(tmp_path, names=("locked/inside", "old"))
    real_scandir = os.scandir

    def spy(path):
        locked_identity = al._identity(os.stat(root / "locked"))
        scanned_identity = (
            al._identity(os.fstat(path)) if isinstance(path, int)
            else al._identity(os.stat(path))
        )
        if scanned_identity == locked_identity:
            raise PermissionError("denied")
        return real_scandir(path)

    monkeypatch.setattr(al.os, "scandir", spy)
    result = inspect_report(document)
    assert _paths(result) == {str(root / "old")}
    assert [item["path"] for item in result["errors"]] == [str(root / "locked")]
    assert "PermissionError" in result["errors"][0]["error"]
    assert str(root / "locked") in result["errors"][0]["error"]
    assert result["roots"][0]["allocated_quality"] == "LOWER_BOUND"


def test_chmod_unreadable_directory_lowers_allocation_quality(tmp_path, inspect_report):
    """A failed descent leaves a root's allocation incomplete."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("permission bits do not stop the superuser from reading the directory")
    document, root = _fixture(tmp_path, names=("locked/inside", "old"))
    locked = root / "locked"
    locked.chmod(0o000)
    try:
        result = inspect_report(document)
    finally:
        locked.chmod(0o700)
    assert result["roots"][0]["allocated_quality"] == "LOWER_BOUND"
    assert result["roots"][0]["size"] == os.stat(locked).st_size + 8
    assert [item["path"] for item in result["errors"]] == [str(locked)]


@pytest.mark.parametrize("failure", [RuntimeError("loop"), OSError("vanished")])
def test_a_failure_on_one_entry_is_recorded_and_the_walk_goes_on(
    tmp_path, inspect_report, monkeypatch, failure,
):
    """RuntimeError and OSError are per-entry facts, never a crash."""
    document, root = _fixture(tmp_path, names=("bad", "good"))

    os.utime(root / "bad", (NOW - 3 * DAY - 1,) * 2)
    real = al._last_change

    def failing(metadata):
        if int(metadata.st_mtime) == NOW - 3 * DAY - 1:
            raise failure
        return real(metadata)

    monkeypatch.setattr(al, "_last_change", failing)
    result = inspect_report(document)
    assert _paths(result) == {str(root / "good")}
    assert [item["path"] for item in result["errors"]] == [str(root / "bad")]
    assert type(failure).__name__ in result["errors"][0]["error"]
    assert result["roots"][0]["allocated_quality"] == "LOWER_BOUND"


def test_unhashable_file_is_recorded_and_counted_unhashed(tmp_path, inspect_report, monkeypatch):
    """A file that cannot be read while hashing is reported, not dropped."""
    document, root = _fixture(tmp_path, names=("first", "second"))

    def refuse(path, identity):
        raise PermissionError("denied")

    monkeypatch.setattr(al, "_sha256_file", refuse)
    result = inspect_report(document, dedup_min_bytes=1)
    assert not result["dedup_groups"]
    assert result["hashing"]["not_hashed_bytes"] == 16
    assert len(result["errors"]) == 2


def test_out_refused_inside_walked_root(tmp_path, inspect_report):
    """Explicit output cannot overwrite a walked artifact."""
    document, root = _fixture(tmp_path)
    with pytest.raises(IntegrityError, match="--out"):
        inspect_report(document, out=root / "result.json")


def test_out_refused_through_symlink_into_root(tmp_path, inspect_report):
    """Resolving output links prevents a lexical path escape."""
    document, root = _fixture(tmp_path)
    link = tmp_path / "alias"
    link.symlink_to(root, target_is_directory=True)
    with pytest.raises(IntegrityError, match="--out"):
        inspect_report(document, out=link / "result.json")


def test_out_refused_through_a_case_variant_of_the_root(tmp_path, inspect_report):
    """A case variant of a walked root is still inside it."""
    document, root = _fixture(tmp_path)
    variant = _case_insensitive(root)
    with pytest.raises(IntegrityError, match="--out"):
        inspect_report(document, out=variant / "result.json")


def test_out_refused_through_the_firmlink_alias_of_a_walk_false_root(tmp_path, inspect_report):
    """The Data-volume spelling of another owner's directory is that directory."""
    document, root = _fixture(tmp_path, names=("keep",))
    document["roots"][0].update(walk=False, owner="shared")
    alias = _firmlink_alias(root)
    with pytest.raises(IntegrityError, match="--out"):
        inspect_report(document, out=alias / "result.json")


def test_out_refused_inside_a_protected_tree(tmp_path, inspect_report):
    """A protected install must not receive a stray report file."""
    document, root = _fixture(tmp_path)
    pin = tmp_path / "pin"
    pin.mkdir()
    document["protect"] = [str(pin)]
    with pytest.raises(IntegrityError, match="--out"):
        inspect_report(document, out=pin / "result.json")


def test_out_never_overwrites_a_protected_or_reference_file(tmp_path, inspect_report):
    """An existing file is refused whatever it is, and its bytes are untouched."""
    document, root = _fixture(tmp_path)
    ledger = _reference(tmp_path, "ledger line\n")
    document["references"] = [str(ledger)]
    document["protect"] = [str(ledger)]
    with pytest.raises(IntegrityError, match="never overwritten"):
        inspect_report(document, out=ledger)
    assert ledger.read_text() == "ledger line\n"


def _cli(tmp_path, monkeypatch, free=50):
    document, root = _fixture(tmp_path)
    declaration = _declaration(tmp_path, document)
    monkeypatch.setattr(al.gitread, "probe", _no_repository)

    def usage(path):
        return shutil._ntuple_diskusage(100, 100 - free, free)

    monkeypatch.setattr(al.shutil, "disk_usage", usage)
    return [
        "report", "--declarations", str(declaration), "--json",
        "--warn-bytes", "0", "--critical-bytes", "0",
    ]


def test_cli_exit_zero_for_normal_report(tmp_path, monkeypatch, capsys):
    """A healthy report returns 0 and prints parseable JSON."""
    arguments = _cli(tmp_path, monkeypatch)
    assert al.main(arguments) == 0
    assert "disk_status" in json.loads(capsys.readouterr().out)


def test_cli_text_report_names_every_section(tmp_path, monkeypatch, capsys):
    """The text rendering carries every section and no Python reprs."""
    arguments = _cli(tmp_path, monkeypatch)
    assert al.main([item for item in arguments if item != "--json"]) == 0
    text = capsys.readouterr().out
    for heading in (
        "Filesystem status:", "Roots:", "Classification counts:", "Protections:",
        "Deduplication groups:", "Deletion proposals (no action taken):",
        "Recoverable bytes by risk:", "Truncated:",
    ):
        assert heading in text
    assert "{" not in text and "[" not in text


def test_cli_exit_one_for_critical_disk(tmp_path, monkeypatch, capsys):
    """A CRITICAL filesystem returns 1 with its complete report."""
    assert al.main(_cli(tmp_path, monkeypatch, free=4)) == 1
    assert '"status": "CRITICAL"' in capsys.readouterr().out


def test_cli_exit_two_for_integrity_refusal(tmp_path, capsys):
    """Integrity refusals use errors.run_cli and status 2."""
    path = _declaration(tmp_path, {"unknown": True})
    assert al.main(["report", "--declarations", str(path)]) == 2
    assert "REFUSED HX_INTEGRITY" in capsys.readouterr().out


def test_cli_exit_two_for_missing_root(tmp_path, monkeypatch, capsys):
    """A missing root is a refusal with status 2, never CRITICAL's status 1."""
    arguments = _cli(tmp_path, monkeypatch)
    document = json.loads(Path(arguments[2]).read_text())
    document["roots"][0]["path"] = str(tmp_path / "missing")
    Path(arguments[2]).write_text(json.dumps(document))
    assert al.main(arguments) == 2
    assert "REFUSED HX_INTEGRITY" in capsys.readouterr().out


def test_cli_exit_two_for_usage_error():
    """argparse preserves its usage error exit status."""
    with pytest.raises(SystemExit) as raised:
        al.main(["report"])
    assert raised.value.code == 2


def test_cli_out_writes_only_explicit_external_output(tmp_path, monkeypatch):
    """The sole filesystem output is the caller's external report file."""
    arguments = _cli(tmp_path, monkeypatch)
    output = tmp_path / "result.json"
    assert al.main(arguments + ["--out", str(output)]) == 0
    assert "proposals" in json.loads(output.read_text())


def test_cli_out_that_exists_exits_two_and_keeps_the_file(tmp_path, monkeypatch, capsys):
    """Exclusive create: an existing file is never opened for writing."""
    arguments = _cli(tmp_path, monkeypatch)
    output = tmp_path / "result.json"
    output.write_text("precious")
    assert al.main(arguments + ["--out", str(output)]) == 2
    assert output.read_text() == "precious"
    assert "REFUSED" in capsys.readouterr().out


def test_write_output_is_exclusive_even_if_the_file_appears_late(tmp_path):
    """The check can race; the open itself refuses to reuse an existing file."""
    output = tmp_path / "late.json"
    output.write_text("precious")
    with pytest.raises(IntegrityError, match="cannot create"):
        al._write_output(str(output), "body")
    assert output.read_text() == "precious"


def _transient_missing(tmp_path):
    document, root, artifact = _evidence(tmp_path, "TRANSIENT")
    artifact.parent.joinpath("elsewhere").mkdir()
    document["evidence_indices"][0]["evidence_dir"] = str(artifact.parent / "elsewhere")
    return document, root, artifact


def test_missing_transient_evidence_is_a_note_not_a_refusal(tmp_path, inspect_report):
    """Only retained evidence must be present; a vanished TRANSIENT file is reported."""
    document, root, artifact = _transient_missing(tmp_path)
    result = inspect_report(document)
    assert len(result["notes"]) == 1
    assert "TRANSIENT" in result["notes"][0]
    assert "absent from the evidence directory" in result["notes"][0]
    assert str(artifact) in _paths(result)


def test_altered_transient_evidence_is_a_note_not_a_refusal(tmp_path, inspect_report):
    """A TRANSIENT file whose bytes differ from the citation is noted, not protected."""
    document, root, artifact = _evidence(tmp_path, "TRANSIENT")
    artifact.write_bytes(b"tampered")
    os.utime(artifact, (NOW - 3 * DAY,) * 2)
    result = inspect_report(document)
    assert "not the report that was cited" in result["notes"][0]


def test_transient_note_is_rendered_in_the_text_report(tmp_path, inspect_report):
    """A person reading the text report sees the note too."""
    document, root, artifact = _transient_missing(tmp_path)
    assert "Note: evidence index" in al._render(inspect_report(document))


def test_a_clean_evidence_index_has_no_notes(tmp_path, inspect_report):
    """Notes appear only when something is wrong."""
    document, root, artifact = _evidence(tmp_path, "PERMANENT")
    assert inspect_report(document)["notes"] == []


@pytest.mark.parametrize("classification", sorted(al.NEVER_PROPOSE))
def test_never_propose_rules_match_case_insensitively(tmp_path, inspect_report, classification):
    """A rule spelled KEEP/* still protects keep/one, since over-protection is safe."""
    document, root = _fixture(tmp_path, names=("keep/one", "other"), rules=[
        {"glob": "KEEP/*", "class": classification},
        {"glob": "*", "class": "SCRATCH", "retention_days": 0},
    ])
    assert _paths(inspect_report(document)) == {str(root / "other")}


def test_proposable_rules_stay_case_sensitive(tmp_path, inspect_report):
    """A SCRATCH rule spelled KEEP/* does not reach keep/one, so it is not proposed."""
    document, root = _fixture(tmp_path, names=("keep/one",), rules=[
        {"glob": "KEEP/*", "class": "SCRATCH", "retention_days": 0},
    ])
    result = inspect_report(document)
    assert not result["proposals"]
    assert result["classification_counts"] == {"UNKNOWN": 2}


def test_bare_repository_contents_are_never_proposed(tmp_path, inspect_report):
    """HEAD plus objects/ plus refs/ marks a bare repository whose files stay."""
    names = ("bare.git/HEAD", "bare.git/objects/pack/one.pack", "bare.git/refs/heads/main", "x")
    document, root = _fixture(tmp_path, names=names)
    (root / "bare.git" / "HEAD").write_text("ref: refs/heads/main\n")
    os.utime(root / "bare.git" / "HEAD", (NOW - 3 * DAY,) * 2)
    result = inspect_report(document)
    assert _paths(result) == {str(root / "x")}
    assert al.GIT_INTERNALS_REASON in _reasons(result, root / "bare.git/objects/pack/one.pack")


def test_walked_root_that_is_a_bare_repository_is_protected(tmp_path, inspect_report):
    """The root itself can be the bare repository."""
    document, root = _fixture(tmp_path, names=("HEAD", "objects/one", "refs/heads/main"))
    assert not inspect_report(document)["proposals"]


def test_directory_with_head_alone_is_not_a_bare_repository(tmp_path, inspect_report):
    """All three parts are required, so an unrelated HEAD file protects nothing."""
    document, root = _fixture(tmp_path, names=("plain/HEAD", "plain/other"))
    assert _paths(inspect_report(document)) == {
        str(root / "plain" / "HEAD"), str(root / "plain" / "other"),
    }


def _subdirectory_fixture(tmp_path, names):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    root = repo / "sub"
    root.mkdir()
    for name in names:
        _old(root / name)
    document = {
        "roots": [{"path": str(root), "owner": "rp", "walk": True}],
        "rules": [dict(CACHE_RULE)], "protect": [], "references": [], "evidence_indices": [],
    }
    return document, repo, root


def test_tracked_files_are_protected_for_a_root_inside_a_repository(tmp_path, inspect_report):
    """The repository is classified at its top level and tracked paths map back."""
    document, repo, root = _subdirectory_fixture(tmp_path, ("src/app.py", "build.log"))
    seen = []

    def classify(path):
        seen.append(Path(path))
        return SimpleNamespace(
            tracked_product=["sub/src/app.py"], ignored_private=[], safe_generated=[], unknown=[],
        )

    result = inspect_report(document, git_reader=_git_reader(repo), workspace_reader=classify)
    assert seen == [repo]
    assert _paths(result) == {str(root / "build.log")}
    assert al.TRACKED_REASON in _reasons(result, root / "src" / "app.py")


def test_unmappable_repository_top_level_protects_the_whole_root(tmp_path, inspect_report):
    """If the top level is not an ancestor of the walk, nothing can be shown untracked."""
    document, repo, root = _subdirectory_fixture(tmp_path, ("build.log",))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    def reader(path, *arguments):
        answer = _git_reader(repo)(path, *arguments)
        if arguments == ("rev-parse", "--show-toplevel"):
            answer.value = str(elsewhere)
        return answer

    result = inspect_report(document, git_reader=reader)
    assert not result["proposals"]
    assert al.UNMAPPED_REASON in _reasons(result, root / "build.log")


def test_ignored_files_are_protected_unless_explicitly_reclaimable(tmp_path, inspect_report):
    """Git-ignored files may be private; only a SCRATCH or CACHE rule releases them."""
    names = ("kept.bin", "new", "cache.log", "scratch.tmp")
    document, root = _fixture(tmp_path, names=names, rules=[
        {"glob": "kept.bin", "class": "SUPERSEDED", "superseded_by": "new"},
        {"glob": "new", "class": "ACTIVE"},
        {"glob": "cache.log", "class": "CACHE", "regenerable_from": "recipe"},
        {"glob": "scratch.tmp", "class": "SCRATCH", "retention_days": 0},
    ])
    (root / ".git").mkdir()
    result = inspect_report(
        document,
        git_reader=_git_reader(root, ignored="\0".join(["kept.bin", "cache.log", "scratch.tmp"])),
    )
    assert _paths(result) == {str(root / "cache.log"), str(root / "scratch.tmp")}
    assert al.IGNORED_REASON in _reasons(result, root / "kept.bin")


def test_files_git_does_not_report_as_ignored_stay_proposable(tmp_path, inspect_report):
    """Only the ignored paths are held back."""
    document, root = _superseded(tmp_path)
    (root / ".git").mkdir()
    result = inspect_report(document, git_reader=_git_reader(root, ignored=""))
    assert _paths(result) == {str(root / "old")}


def test_unlistable_ignored_files_protect_the_repository(tmp_path, inspect_report):
    """If Git cannot list ignored files, none of them can be shown to be public."""
    document, root = _fixture(tmp_path)
    (root / ".git").mkdir()
    result = inspect_report(document, git_reader=_git_reader(root, ignored_known=False))
    assert not result["proposals"]
    assert al.IGNORED_UNKNOWN_REASON in _reasons(result, root / "old")


def _outside_link(tmp_path, root, name):
    outside = tmp_path / "outside"
    outside.mkdir(exist_ok=True)
    os.link(root / name, outside / name)
    return outside / name


def test_hardlink_with_a_link_outside_the_roots_is_not_recoverable(tmp_path, inspect_report):
    """Removing one name frees nothing while another name survives outside the walk."""
    document, root = _fixture(tmp_path)
    _outside_link(tmp_path, root, "old")
    result = inspect_report(document)
    proposal = result["proposals"][0]
    assert proposal["size"] == 8
    assert proposal["external_links"] == 1
    assert proposal["recoverable_bytes"] == 0
    assert "frees no space" in proposal["reason"]
    assert result["recoverable_bytes_by_risk"] == {"LOW": 0, "MEDIUM": 0, "HIGH": 0}


def test_hardlink_with_every_link_inside_the_roots_is_recoverable(tmp_path, inspect_report):
    """All names are in the walk, so the bytes count once."""
    document, root = _fixture(tmp_path, names=("a.bin",))
    os.link(root / "a.bin", root / "b.bin")
    proposal = inspect_report(document)["proposals"][0]
    assert proposal["external_links"] == 0
    assert proposal["recoverable_bytes"] == 8


def test_text_report_labels_externally_linked_proposals(tmp_path, inspect_report):
    """The label is visible to a person reading the text report."""
    document, root = _fixture(tmp_path)
    _outside_link(tmp_path, root, "old")
    assert "outside the walked roots" in al._render(inspect_report(document))


def test_dedup_does_not_count_externally_linked_copies(tmp_path, inspect_report):
    """Two equal copies where one has an outside link recover one copy, not two."""
    document, root = _fixture(tmp_path, names=("first", "second", "third"))
    _outside_link(tmp_path, root, "first")
    group = inspect_report(document, dedup_min_bytes=1)["dedup_groups"][0]
    assert group["externally_linked"] == [str(root / "first")]
    assert group["recoverable_if_deduplicated"] == 16
    _outside_link(tmp_path, root, "second")
    group = inspect_report(document, dedup_min_bytes=1)["dedup_groups"][0]
    assert group["recoverable_if_deduplicated"] == 8


def test_out_nested_two_levels_inside_a_root_is_refused(tmp_path, inspect_report):
    """The directories need not exist: the nearest existing ancestor decides."""
    document, root = _fixture(tmp_path)
    with pytest.raises(IntegrityError, match="--out"):
        inspect_report(document, out=root / "new" / "deeper" / "result.json")


def test_out_nested_two_levels_inside_a_protected_tree_is_refused(tmp_path, inspect_report):
    """A protected install does not receive a report in a subdirectory not yet created."""
    document, root = _fixture(tmp_path)
    pin = tmp_path / "pin"
    pin.mkdir()
    document["protect"] = [str(pin)]
    with pytest.raises(IntegrityError, match="--out"):
        inspect_report(document, out=pin / "new" / "deeper" / "result.json")


def test_out_nested_two_levels_inside_a_walk_false_root_is_refused(tmp_path, inspect_report):
    """Another owner's tree gets nothing, however deep the new path."""
    document, root = _fixture(tmp_path)
    document["roots"][0].update(walk=False, owner="shared")
    with pytest.raises(IntegrityError, match="--out"):
        inspect_report(document, out=root / "new" / "deeper" / "result.json")


def test_out_nested_outside_every_tree_is_accepted(tmp_path, inspect_report):
    """The refusal is specific to declared trees."""
    document, root = _fixture(tmp_path)
    assert inspect_report(document, out=tmp_path / "elsewhere" / "deeper" / "result.json")


def test_child_declared_before_parent_walked_roots_are_refused(tmp_path, inspect_report):
    """Overlap does not depend on which root is declared first."""
    document, root = _fixture(tmp_path, names=("sub/big",))
    document["roots"].insert(0, {"path": str(root / "sub"), "owner": "rp", "walk": True})
    with pytest.raises(IntegrityError, match="overlap"):
        inspect_report(document)


def test_walked_child_declared_before_walk_false_parent_is_refused(tmp_path, inspect_report):
    """A walked root nested in an opaque root is refused whatever the order."""
    document, root = _fixture(tmp_path, names=("sub/big",))
    child = {"path": str(root / "sub"), "owner": "rp", "walk": True}
    parent = {"path": str(root), "owner": "shared", "walk": False}
    document["roots"] = [child, parent]
    with pytest.raises(IntegrityError, match="walk:false"):
        inspect_report(document)


def test_walk_false_child_declared_before_walked_parent_is_not_entered(
    tmp_path, inspect_report, monkeypatch,
):
    """An opaque child is respected even when it is declared before its walked parent."""
    document, root = _fixture(tmp_path, names=("other/hidden", "old"))
    opaque = {"path": str(root / "other"), "owner": "shared", "walk": False}
    document["roots"].insert(0, opaque)
    _opaque_spy(monkeypatch, root / "other")
    assert _paths(inspect_report(document)) == {str(root / "old")}


FORBIDDEN_CALLS = [
    "os.unlink('x')", "os.remove('x')", "os.rmdir('x')", "os.removedirs('x')",
    "shutil.rmtree('x')", "shutil.move('a', 'b')", "os.rename('a', 'b')",
    "os.renames('a', 'b')", "os.replace('a', 'b')", "Path('x').replace('y')",
    "Path('x').unlink()", "Path('x').rmdir()", "Path('x').rename('y')",
    "Path('x').truncate()", "os.truncate('x', 0)", "os.ftruncate(3, 0)",
    "Path('x').write_text('')", "Path('x').write_bytes(b'')",
    "shutil.copy('a', 'b')", "shutil.copy2('a', 'b')", "shutil.copyfile('a', 'b')",
    "shutil.copytree('a', 'b')", "shutil.copyfileobj(a, b)",
    "os.system('rm x')", "os.popen('rm x')", "os.execv('x', [])", "os.spawnv(0, 'x', [])",
    "subprocess.run(['rm', 'x'])", "os.mkdir('x')", "os.makedirs('x')",
    "os.symlink('a', 'b')", "os.link('a', 'b')", "os.chmod('x', 0)", "os.utime('x')",
    "Path('x').touch()", "Path('x').mkdir()", "Path('x').symlink_to('y')",
    "stream.write('x')", "stream.writelines(['x'])", "os.fdopen(3, 'w')",
    "open('x', 'w')", "open('x', 'a')", "open('x', 'r+')", "open('x', 'x')",
    "open('x', mode='w')", "open('x', mode='ab')", "open('x', mode)",
    "Path('x').open('w')", "Path('x').open(mode='a')", "Path('x').open('x')",
    "path.open('wb')", "io.open('x', 'w')", "os.open('x', os.O_WRONLY)",
    "os.open('x', os.O_RDWR | os.O_CREAT)", "os.open('x', os.O_RDONLY | os.O_TRUNC)",
    "os.open('x', 1)", "os.open('x', flags=os.O_APPEND)",
    "getattr(os, 'unlink')('x')", "getattr(shutil, 'rmtree')('x')",
    "getattr(pathlib, 'Path')('x')", "eval('os.remove(1)')", "exec('import os')",
    "__import__('os').remove('x')",
    "gone = os.remove", "gone = Path('x').unlink", "alias = shutil.rmtree",
    "o.remove('x')", "p.unlink()",
    "open('x', 'w' + suffix)", "open('x', mode + 'b')", "open('x', mode=build())",
    "open(*arguments)", "open('x', **options)", "Path('x').open(*arguments)",
    "os.open('x', flags)", "os.open('x', os.O_RDONLY | extra)",
    "opener = open", "opener = io.open", "handles = [open]", "(opener or open)('x', 'rb')",
    "def open(path):\n        return path",
    "io.FileIO('x')", "io.FileIO('x', 'w')", "FileIO('x', 'w')",
    "os.posix_spawn('x', [], {})", "os.posix_spawnp('x', [], {})", "os.execv('x', [])",
    "os.execvp('x', [])", "os.spawnl(0, 'x')", "os.spawnvp(0, 'x', [])",
    "tempfile.mkstemp()", "tempfile.NamedTemporaryFile()", "tempfile.TemporaryDirectory()",
    "tempfile.mkdtemp()",
    "os.__dict__['remove']('x')", "Path.__dict__['unlink']", "path.__dict__",
    "__builtins__", "path.__globals__",
    "logging.FileHandler('x')", "logging.handlers.RotatingFileHandler('x')",
    "logging.handlers.WatchedFileHandler('x')", "FileHandler('x')",
    "zipfile.ZipFile('x', 'w')", "zipfile.ZipFile('x', 'a')", "zipfile.ZipFile('x', 'x')",
    "zipfile.ZipFile('x', mode)", "zipfile.ZipFile('x', mode='w')",
    "zipfile.ZipFile(**options)", "ZipFile('x', 'w')", "zipfile.PyZipFile('x', 'w')",
    "tarfile.open('x', 'w')",
]

FORBIDDEN_IMPORTS = [
    "from os import remove", "from os import unlink as gone", "from os import system",
    "from os import *", "from shutil import rmtree", "from shutil import move as shift",
    "from shutil import copyfile", "from pathlib import unlink", "import subprocess",
    "from subprocess import run", "from os import rename, replace", "import subprocess as sp",
    "from io import open", "from os import open as fd_open", "from io import FileIO",
    "import tempfile", "from tempfile import mkdtemp", "from tempfile import *",
    "from logging import FileHandler", "from logging.handlers import RotatingFileHandler",
    "from os import posix_spawn", "from os import execv", "from os import spawnl",
    "import tempfile as scratch",
]

ALLOWED_SNIPPETS = [
    "open('x')", "open('x', 'r')", "open('x', 'rb')", "open('x', mode='rb')",
    "Path('x').open()", "Path('x').open('rb')", "Path('x').read_text()",
    "os.open('x', os.O_RDONLY)", "os.stat('x')", "os.scandir('x')", "shutil.disk_usage('x')",
    "'a-b'.replace('-', '_')", "f'{name}'.replace('a', 'b')", "name.upper()",
    "items.pop()", "items.discard(1)", "os.path.realpath('x')",
    "zipfile.ZipFile('x')", "zipfile.ZipFile('x', 'r')", "ZipFile('x', mode='r')",
    "tarfile.open('x', 'r:gz')", "open('x', 'rb', 0)", "logging.getLogger('x')",
]


DESTRUCTIVE_NAMES = frozenset({
    "unlink", "remove", "rmdir", "removedirs", "rmtree", "move", "rename", "renames",
    "replace", "truncate", "ftruncate", "write_text", "write_bytes", "system", "popen",
    "mkdir", "makedirs", "symlink", "link", "mkfifo", "chmod", "chown", "utime",
    "touch", "write", "writelines", "fdopen", "symlink_to", "hardlink_to", "link_to",
    "posix_spawn", "posix_spawnp", "fork", "forkpty", "FileIO",
})
DESTRUCTIVE_PREFIXES = ("copy", "exec", "spawn")
DYNAMIC_CALLS = frozenset({
    "getattr", "eval", "exec", "compile", "__import__", "vars", "globals", "locals",
})
ESCAPE_ATTRIBUTES = frozenset({
    "__dict__", "__builtins__", "__globals__", "__getattribute__", "__subclasses__",
})
FORBIDDEN_MODULES = frozenset({"subprocess", "tempfile"})
READ_FLAGS = frozenset({"O_RDONLY", "O_NONBLOCK", "O_NOFOLLOW", "O_CLOEXEC", "O_DIRECTORY"})
OPEN_MODULES = frozenset({
    "os", "io", "builtins", "gzip", "bz2", "lzma", "codecs", "tarfile", "zipfile",
})


def _is_literal_string(node):
    return isinstance(node, ast.JoinedStr) or (
        isinstance(node, ast.Constant) and isinstance(node.value, str)
    )


def _is_destructive(name):
    return (
        name in DESTRUCTIVE_NAMES or name.startswith(DESTRUCTIVE_PREFIXES)
        or name.endswith("FileHandler")
    )


def _allowed_writes(tree):
    """The one exclusive create permitted: open(path, "x") inside _write_output."""
    allowed = set()
    for function in ast.walk(tree):
        if isinstance(function, ast.FunctionDef) and function.name == "_write_output":
            allowed |= {
                id(call) for call in ast.walk(function)
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                and call.func.id == "open" and len(call.args) > 1
                and isinstance(call.args[1], ast.Constant) and call.args[1].value == "x"
            }
    return allowed


def _import_violations(node):
    found = []
    line = node.lineno
    if isinstance(node, ast.Import):
        found += [
            f"import {alias.name} (line {line})" for alias in node.names
            if alias.name.split(".")[0] in FORBIDDEN_MODULES
        ]
        return found
    module = (node.module or "").split(".")[0]
    for alias in node.names:
        if (
            module in FORBIDDEN_MODULES or alias.name == "*" or _is_destructive(alias.name)
            or alias.name == "open" or alias.name in ESCAPE_ATTRIBUTES
            or (module == "shutil" and alias.name != "disk_usage")
        ):
            found.append(f"from {node.module} import {alias.name} (line {line})")
    return found


def _violations(source):
    """Every way a module's source could remove, move, truncate or overwrite a path.

    Both the destructive names and the aliasing routes to them are refused, and
    the module's single permitted write is the exclusive create of ``--out``.
    """
    tree = ast.parse(source)
    found = []
    allowed = _allowed_writes(tree)
    if len(allowed) > 1:
        found.append("more than one exclusive create")
    called = {id(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            found += _import_violations(node)
        elif isinstance(node, ast.Attribute):
            if node.attr == "replace" and _is_literal_string(node.value):
                continue
            if _is_destructive(node.attr) or node.attr in ESCAPE_ATTRIBUTES:
                found.append(f"{node.attr} (line {line})")
            elif node.attr == "open" and id(node) not in called:
                found.append(f"open referenced without a call (line {line})")
        elif isinstance(node, ast.Name):
            if node.id in FORBIDDEN_MODULES or node.id in ESCAPE_ATTRIBUTES:
                found.append(f"{node.id} (line {line})")
            elif node.id == "open" and id(node) not in called:
                found.append(f"open rebound or referenced without a call (line {line})")
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name == "open":
            found.append(f"open redefined (line {line})")
        elif isinstance(node, ast.arg) and node.arg == "open":
            found.append(f"open rebound as a parameter (line {line})")
        elif isinstance(node, ast.Call):
            found += _call_violations(node, allowed)
    return found


def _static_argument(argument, os_flags):
    """Whether an open() mode or flags argument can be read without running the code."""
    if isinstance(argument, ast.Constant):
        return True
    if os_flags and isinstance(argument, ast.BinOp) and isinstance(argument.op, ast.BitOr):
        return _static_argument(argument.left, True) and _static_argument(argument.right, True)
    return (
        os_flags and isinstance(argument, ast.Attribute) and argument.attr.startswith("O_")
        and isinstance(argument.value, ast.Name) and argument.value.id == "os"
    )


def _zip_violations(call):
    mode = call.args[1] if len(call.args) > 1 else None
    for item in call.keywords:
        if item.arg is None:
            return [f"ZipFile with unreadable arguments (line {call.lineno})"]
        if item.arg == "mode":
            mode = item.value
    if any(isinstance(item, ast.Starred) for item in call.args):
        return [f"ZipFile with unreadable arguments (line {call.lineno})"]
    if mode is not None and not (isinstance(mode, ast.Constant) and mode.value == "r"):
        return [f"ZipFile outside read mode (line {call.lineno})"]
    return []


def _call_violations(call, allowed):
    function = call.func
    name = function.id if isinstance(function, ast.Name) else getattr(function, "attr", "")
    found = []
    if isinstance(function, ast.Name) and (name in DYNAMIC_CALLS or _is_destructive(name)):
        found.append(f"{name} (line {call.lineno})")
    if name in {"ZipFile", "PyZipFile"}:
        found += _zip_violations(call)
    if name != "open" or id(call) in allowed:
        return found
    root = function
    while isinstance(root, ast.Attribute):
        root = root.value
    module_like = isinstance(function, ast.Name) or (
        isinstance(root, ast.Name) and root.id in OPEN_MODULES
    )
    os_flags = isinstance(root, ast.Name) and root.id == "os"
    if any(isinstance(item, ast.Starred) for item in call.args) or any(
        item.arg is None for item in call.keywords
    ):
        return [*found, f"open with unreadable arguments (line {call.lineno})"]
    arguments = call.args[1:] if module_like else call.args
    arguments = [
        *arguments, *(item.value for item in call.keywords if item.arg in {"mode", "flags"}),
    ]
    for argument in arguments:
        if not _static_argument(argument, os_flags):
            found.append(f"open mode is not a literal (line {call.lineno})")
            continue
        for inner in ast.walk(argument):
            if isinstance(inner, ast.Constant) and isinstance(inner.value, str):
                if any(flag in inner.value for flag in "wax+"):
                    found.append(f"open with write mode {inner.value!r} (line {call.lineno})")
            elif isinstance(inner, ast.Constant) and isinstance(inner.value, int):
                if os_flags and inner.value:
                    found.append(f"os.open with numeric flags (line {call.lineno})")
            elif isinstance(inner, ast.Attribute) and inner.attr.startswith("O_"):
                if inner.attr not in READ_FLAGS:
                    found.append(f"os.open with {inner.attr} (line {call.lineno})")
    return found


def _wrapped(snippet):
    return "\n".join([
        "import os", "import shutil", "from pathlib import Path", "",
        "def f(path, name, stream, items, mode):", f"    {snippet}", "",
    ])


@pytest.mark.parametrize("snippet", FORBIDDEN_CALLS)
def test_guard_rejects_every_forbidden_call_form(snippet):
    """Each destructive or write form the guard names is caught on its own."""
    assert _violations(_wrapped(snippet)), snippet


@pytest.mark.parametrize("statement", FORBIDDEN_IMPORTS)
def test_guard_rejects_imports_of_destructive_names_and_aliases(statement):
    """Importing a destructive name, even under another name, is already a violation."""
    assert _violations(statement + "\n"), statement


@pytest.mark.parametrize("snippet", ALLOWED_SNIPPETS)
def test_guard_allows_reads_and_string_replace(snippet):
    """The guard must not refuse the read-only calls and string methods the module uses."""
    assert _violations(_wrapped(snippet)) == [], snippet


def test_guard_allows_exactly_one_exclusive_create_in_write_output():
    """The single permitted write is open(path, 'x') inside _write_output."""
    allowed = "def _write_output(path):\n    with open(path, 'x') as stream:\n        pass\n"
    assert _violations(allowed) == []
    two = allowed + "    with open(path, 'x') as other:\n        pass\n"
    assert _violations(two)
    elsewhere = "def other(path):\n    with open(path, 'x') as stream:\n        pass\n"
    assert _violations(elsewhere)
    assert _violations("def _write_output(path):\n    open(path, 'w')\n")


def test_guard_rejects_str_replace_on_a_non_literal_receiver():
    """Only a string literal receiver is exempt: os.replace and Path.replace share the name."""
    assert _violations("name.replace('a', 'b')\n")
    assert _violations("os.replace('a', 'b')\n")
    assert not _violations("'a'.replace('a', 'b')\n")


def test_module_has_no_destructive_or_write_form_and_one_exclusive_create():
    """The shipped source passes the guard, and the one permitted write really exists."""
    source = Path(al.__file__).read_text()
    assert _violations(source) == []
    creates = [
        node for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        and node.func.id == "open" and len(node.args) > 1
        and isinstance(node.args[1], ast.Constant) and node.args[1].value == "x"
    ]
    assert len(creates) == 1


def test_real_gitread_workspace_integration(tmp_path):
    """Coordinator integration uses real readers on a tiny hand-built Git fixture."""
    document, root = _fixture(tmp_path)
    metadata = root / ".git"
    (metadata / "objects").mkdir(parents=True)
    (metadata / "refs" / "heads").mkdir(parents=True)
    (metadata / "HEAD").write_text("ref: refs/heads/fixture\n")
    (metadata / "config").write_text("[core]\n\trepositoryformatversion = 0\n\tbare = false\n")
    answer = al.gitread.probe(root, "rev-parse", "--show-toplevel")
    if not answer.answered and "barrier" in answer.cause:
        pytest.skip("coordinator integration: gitread barrier unavailable in this sandbox")
    assert answer.answered and answer.ok, answer.cause
    result = al.report(document)
    assert not result["proposals"]
    assert al.DIRTY_REASON in _reasons(result, root / "old")
    assert result["workspace_classification"][str(root)]["unknown"] >= 1
    unpushed = al.gitread.probe(root, "rev-list", "--branches", "--not", "--remotes", "-n", "1")
    assert unpushed.answered, unpushed.cause
    listing = al.gitread.probe(
        root, "ls-files", "--others", "--ignored", "--exclude-standard", "-z",
    )
    assert listing.answered and listing.ok, listing.cause
