"""Flag-free copies and closure behavior for sterile construction."""
import ast
import json
import os
import stat
import subprocess
from types import SimpleNamespace
from pathlib import Path

import pytest

import gitread
import sterile
import temp_scope
from errors import GitRefusal
from temp_scope import TempScopeRefused


_FORBIDDEN = ("UF_IMMUTABLE", "UF_APPEND", "UF_NOUNLINK", "UF_HIDDEN",
              "SF_IMMUTABLE", "SF_APPEND", "SF_NOUNLINK")


def _git(repo, *args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _repo(path):
    path.mkdir(parents=True)
    _git(path, "init", "-q", "--initial-branch=main")
    _git(path, "config", "user.name", "Flag Test")
    _git(path, "config", "user.email", "flag@example.invalid")
    (path / "tracked.txt").write_text("same answer\n")
    _git(path, "add", "tracked.txt")
    _git(path, "commit", "-qm", "seed")
    return path


def _flag_api():
    names = ("UF_IMMUTABLE", "UF_HIDDEN")
    if not hasattr(os, "chflags") or not hasattr(os, "lchflags") or any(
            not hasattr(stat, name) for name in names):
        pytest.skip("BSD file flags are unavailable")
    return stat.UF_IMMUTABLE | stat.UF_HIDDEN


def _clear_flags(paths):
    if not hasattr(os, "chflags"):
        return
    clear = getattr(stat, "UF_IMMUTABLE", 0) | getattr(stat, "UF_APPEND", 0)
    for path in paths:
        try:
            os.chflags(path, path.lstat().st_flags & ~clear, follow_symlinks=False)
        except (FileNotFoundError, OSError):
            pass


def _clear_tree_flags(root):
    if not root.exists():
        return
    entries = [root]
    for directory, dirs, files in os.walk(root, followlinks=False):
        entries.extend(Path(directory) / name for name in [*dirs, *files])
    _clear_flags(entries)


def _set_subject_flags(repo):
    flags = _flag_api()
    targets = [repo / ".git", repo / ".git" / "info", repo / ".git" / "logs",
               repo / ".git" / "HEAD"]
    snapshots = {path: (path.read_bytes() if path.is_file() else None,
                        path.lstat().st_mtime_ns, path.lstat().st_flags) for path in targets}
    for path in targets:
        os.chflags(path, path.lstat().st_flags | flags, follow_symlinks=False)
    return targets, snapshots


def _subject_git_snapshot(repo):
    result = {}
    for directory, dirs, files in os.walk(repo / ".git", followlinks=False):
        for name in [".", *dirs, *files]:
            path = Path(directory) if name == "." else Path(directory) / name
            info = path.lstat()
            data = path.read_bytes() if stat.S_ISREG(info.st_mode) else None
            result[str(path.relative_to(repo / ".git"))] = (data, info.st_mtime_ns, info.st_flags)
    return result


def _assert_no_flags(root):
    forbidden = sum(getattr(stat, name, 0) for name in _FORBIDDEN)
    for directory, dirs, files in os.walk(root, followlinks=False):
        for name in [".", *dirs, *files]:
            path = Path(directory) if name == "." else Path(directory) / name
            assert not path.lstat().st_flags & forbidden, path


def _ledger_events():
    ledger = Path(os.environ["RP_TEMP_LEDGER"])
    return [json.loads(line) for line in ledger.read_text().splitlines()]


@pytest.mark.parametrize("with_view", [False, True])
def test_subject_git_flags_do_not_enter_constructed_state(tmp_path, with_view):
    _flag_api()
    subject = _repo(tmp_path / "subject")
    if with_view:
        _repo(subject / "nested")
    baseline = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=subject,
                              check=True, capture_output=True, text=True).stdout
    targets, _snapshots = _set_subject_flags(subject)
    git_snapshot = _subject_git_snapshot(subject)
    for path in targets:
        assert path.lstat().st_flags & (stat.UF_IMMUTABLE | stat.UF_HIDDEN)
    read = None
    try:
        read = sterile.build(subject, needs_working_tree=with_view)
        assert read.head == baseline.strip()
        _assert_no_flags(read.scratch)
        copied_head = read.gitdir / "HEAD"
        subject_head = subject / ".git" / "HEAD"
        assert stat.S_IMODE(copied_head.stat().st_mode) == stat.S_IMODE(subject_head.stat().st_mode)
        assert copied_head.stat().st_mtime_ns == subject_head.stat().st_mtime_ns
        assert _subject_git_snapshot(subject) == git_snapshot
        scratch = read.scratch
        assert read.discard_outcome() is None
        assert not scratch.exists()
        assert _ledger_events()[-1]["event"] == "remove"
        answer = gitread.probe(subject, "rev-parse", "--verify", "HEAD")
        assert answer.ok and answer.value == baseline.strip()
    finally:
        if read is not None:
            _clear_tree_flags(read.scratch)
            if not read.scope.closed:
                assert read.discard_outcome() is None
        _clear_tree_flags(Path(os.environ["RP_TEMP_ROOT"]))
        _clear_flags(targets)


def test_flagged_working_tree_file_is_copied_without_flag_and_closed(tmp_path):
    flags = _flag_api()
    subject = _repo(tmp_path / "subject")
    _repo(subject / "nested")
    source = subject / "tracked.txt"
    os.chflags(source, source.lstat().st_flags | stat.UF_IMMUTABLE, follow_symlinks=False)
    read = None
    try:
        read = sterile.build(subject)
        copied = read.worktree / "tracked.txt"
        assert copied.read_bytes() == source.read_bytes()
        assert stat.S_IMODE(copied.stat().st_mode) == stat.S_IMODE(source.stat().st_mode)
        assert copied.stat().st_mtime_ns == source.stat().st_mtime_ns
        assert not copied.lstat().st_flags & flags
        _clear_tree_flags(read.scratch)
        assert read.discard_outcome() is None
        assert _ledger_events()[-1]["event"] == "remove"
    finally:
        if read is not None and not read.scope.closed:
            _clear_tree_flags(read.scratch)
            read.discard()
        if read is not None:
            _clear_tree_flags(Path(os.environ["RP_TEMP_ROOT"]))
        _clear_flags([source])


def test_git_state_copy_refusal_names_actual_failure(tmp_path, monkeypatch):
    subject = _repo(tmp_path / "subject")
    original = sterile.shutil.copyfile

    def fail(source, destination, **kwargs):
        if Path(source).name == "HEAD":
            raise PermissionError("injected source read denial")
        return original(source, destination, **kwargs)

    monkeypatch.setattr(sterile.shutil, "copyfile", fail)
    with pytest.raises(GitRefusal) as caught:
        sterile.build(subject, needs_working_tree=False)
    assert "PermissionError" in str(caught.value)
    assert "entry could not be read or written" in str(caught.value)
    assert "symbolic link" not in str(caught.value)
    assert "errno None: None" not in str(caught.value)


def test_single_directory_listing_excludes_new_commondir_entry(tmp_path, monkeypatch):
    source = tmp_path / ".git"
    destination = tmp_path / "constructed"
    source.mkdir()
    (source / "commondir").write_text("../../outside\n")
    original = os.listdir
    calls = 0

    def changing_listdir(path):
        nonlocal calls
        if Path(path) == source:
            calls += 1
            return [] if calls == 1 else ["commondir"]
        return original(path)

    monkeypatch.setattr(sterile.os, "listdir", changing_listdir)
    sterile._copy_git_directory(source, destination, lambda _root, names: [])
    assert calls == 1
    assert not (destination / "commondir").exists()


def test_copy_error_without_st_flags_is_reported(tmp_path, monkeypatch):
    subject = _repo(tmp_path / "subject")
    original_copy = sterile.shutil.copyfile
    original_lstat = Path.lstat

    def fail(source, destination, **kwargs):
        if Path(source).name == "HEAD":
            raise PermissionError("injected")
        return original_copy(source, destination, **kwargs)

    def stat_without_flags(path):
        info = original_lstat(path)
        if path.name == "HEAD" and path.parent.name == ".git":
            return SimpleNamespace(st_mode=info.st_mode)
        return info

    monkeypatch.setattr(sterile.shutil, "copyfile", fail)
    monkeypatch.setattr(Path, "lstat", stat_without_flags)
    with pytest.raises(GitRefusal, match="PermissionError"):
        sterile.build(subject, needs_working_tree=False)


def test_git_directory_copy_carries_directory_mode_times_and_follows_symlink(tmp_path):
    source = tmp_path / ".git"
    destination = tmp_path / "destination"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    (target / "payload").write_text("followed\n")
    (source / "linked-dir").symlink_to(target, target_is_directory=True)
    os.chmod(source, 0o510)
    stamp = 1_600_000_000_123_456_789
    os.utime(source, ns=(stamp, stamp))
    sterile._copy_git_directory(source, destination, lambda _root, _names: [])
    assert stat.S_IMODE(destination.stat().st_mode) == stat.S_IMODE(source.stat().st_mode)
    assert destination.stat().st_mtime_ns == source.stat().st_mtime_ns
    assert (destination / "linked-dir").is_dir()
    assert not (destination / "linked-dir").is_symlink()
    assert (destination / "linked-dir" / "payload").read_text() == "followed\n"


def test_discard_returns_none_or_close_refusal_with_blocking_flag(tmp_path):
    flags = _flag_api()
    subject = _repo(tmp_path / "subject")
    read = sterile.build(subject, needs_working_tree=False)
    assert read.discard_outcome() is None

    read = sterile.build(subject, needs_working_tree=False)
    blocked = read.scratch / "blocked"
    blocked.write_text("residue")
    os.chflags(blocked, blocked.lstat().st_flags | stat.UF_IMMUTABLE, follow_symlinks=False)
    try:
        refusal = read.discard_outcome()
        assert isinstance(refusal, TempScopeRefused)
        last = _ledger_events()[-1]
        assert "UF_IMMUTABLE" in last["reason"]
        assert "blocked" in last["reason"]
    finally:
        _clear_flags([blocked])
        _clear_tree_flags(Path(os.environ["RP_TEMP_ROOT"]))
        if not read.scope.closed:
            read.discard()


@pytest.mark.parametrize("step", ["build_git_directory", "_build_view", "_refresh_constructed_index",
                                  "_confirm_head", "_environment"])
@pytest.mark.parametrize("kind", [OSError, GitRefusal, RuntimeError, KeyboardInterrupt])
def test_build_closes_scope_after_each_construction_failure(tmp_path, monkeypatch, step, kind):
    subject = _repo(tmp_path / "subject")
    if step == "_build_view":
        _repo(subject / "nested")
    ledger = Path(os.environ["RP_TEMP_LEDGER"])
    closes = []
    original_close = temp_scope.OwnedTempScope.close_leaving_residue

    def count_close(scope):
        if scope.path.name.startswith("rp-sterile-"):
            closes.append(scope.path)
        return original_close(scope)

    monkeypatch.setattr(temp_scope.OwnedTempScope, "close_leaving_residue", count_close)

    def fail(*args, **kwargs):
        raise kind("injected")

    monkeypatch.setattr(sterile, step, fail)
    with pytest.raises(KeyboardInterrupt if kind is KeyboardInterrupt else GitRefusal):
        sterile.build(subject)
    records = [json.loads(line) for line in ledger.read_text().splitlines()]
    assert len(closes) == 1
    assert records[-1]["event"] in {"remove", "refused", "partial"}
    assert not list(Path(os.environ["RP_TEMP_ROOT"]).glob("rp-sterile-*"))


def _structural_violations(module):
    tree = ast.parse(module.read_text())
    aliases = {}
    parents = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent
        if isinstance(parent, ast.Import):
            for alias in parent.names:
                aliases[alias.asname or alias.name.split(".")[0]] = alias.name
        elif isinstance(parent, ast.ImportFrom):
            for alias in parent.names:
                aliases[alias.asname or alias.name] = f"{parent.module}.{alias.name}"

    def enclosing_function(node):
        parent = parents.get(node)
        while parent is not None:
            if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return parent.name
            parent = parents.get(parent)
        return None

    violations = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
        qualified = (f"{aliases.get(func.value.id, func.value.id)}.{func.attr}"
                     if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
                     else aliases.get(func.id, func.id) if isinstance(func, ast.Name) else "")
        if (module.name == "capacity_record.py" and name == "mkstemp"
                and qualified == "tempfile.mkstemp" and enclosing_function(node) == "write"):
            continue
        if name in {"rmtree", "mkdtemp", "mkstemp", "TemporaryDirectory"} or qualified in {
                "shutil.rmtree", "tempfile.mkdtemp", "tempfile.mkstemp", "tempfile.TemporaryDirectory"}:
            violations.append(f"{module.name}:{node.lineno}:{qualified or name}")
        if module.name == "sterile.py" and (name in {"copytree", "copy2", "copystat", "chflags", "lchflags"}
                or qualified in {"shutil.copytree", "shutil.copy2", "shutil.copystat",
                                 "os.chflags", "os.lchflags"}):
            violations.append(f"{module.name}:{node.lineno}:{qualified or name}")
        if any(k.arg == "ignore_errors" and isinstance(k.value, ast.Constant) and k.value.value is True
               for k in node.keywords):
            violations.append(f"{module.name}:{node.lineno}:ignore_errors=True")
    return violations


def test_structural_guard_for_temp_creation_and_copy_metadata():
    tools = Path(__file__).resolve().parents[1]
    violations = []
    for module in tools.glob("*.py"):
        if module.name != "temp_scope.py":
            violations.extend(_structural_violations(module))
    assert violations == []


def test_structural_guard_resolves_import_aliases(tmp_path):
    module = tmp_path / "sterile.py"
    module.write_text("import shutil as s\nfrom os import lchflags as lf\ns.copytree(a, b)\nlf(a, 0)\n")
    violations = _structural_violations(module)
    assert any("copytree" in item for item in violations)
    assert any("lchflags" in item for item in violations)
    module.write_text("from shutil import rmtree as r\nr(path)\n")
    assert any("shutil.rmtree" in item for item in _structural_violations(module))
