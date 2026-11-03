"""Offline ownership and retrofit checks for the candidate temp exception."""
import ast
import json
import os
import shutil
import signal
import stat
import subprocess
import tempfile
from types import SimpleNamespace
from pathlib import Path

import pytest

import capacity
import capacity_record
import evidence_put
import gitread
import sterile
import temp_scope
from errors import GitRefusal, HxError
from temp_scope import OwnedTempScope, TempScopeRefused, WrittenScopeNotClosed

_IMPORT_TIME_RMTREE = shutil.rmtree
_IMPORT_TIME_REMOVE_ENTRY = temp_scope._remove_entry
_IMPORT_TIME_UNLINK = os.unlink
_IMPORT_TIME_RMDIR = os.rmdir


def _after_intent(monkeypatch, action):
    """Run ``action`` once, right after the ``removing`` intent record is durable."""
    real_append = temp_scope._append
    done = []

    def append(path, record):
        real_append(path, record)
        if record["event"] == "removing" and not done:
            done.append(True)
            action()

    monkeypatch.setattr(temp_scope, "_append", append)


def _fd_path(descriptor):
    import fcntl
    if hasattr(fcntl, "F_GETPATH"):
        return os.path.realpath(os.fsdecode(fcntl.fcntl(descriptor, fcntl.F_GETPATH, b"\0" * 1024)).rstrip("\0"))
    return os.path.realpath(os.readlink(f"/proc/self/fd/{descriptor}"))


@pytest.fixture
def real_remover(tmp_path, monkeypatch):
    """The real descriptor-relative deletion, confined to this test's tmp_path."""
    if getattr(os.unlink, "__module__", "posix") not in ("posix", "os", "tl1guard"):
        pytest.skip("the real remover runs only unguarded or under a descriptor-faithful move guard")
    allowed = os.path.realpath(tmp_path)

    def confined(name, dir_fd, is_dir):
        here = _fd_path(dir_fd)
        assert here == allowed or here.startswith(allowed + os.sep), here
        return _IMPORT_TIME_REMOVE_ENTRY(name, dir_fd, is_dir)

    monkeypatch.setattr(temp_scope, "_remove_entry", confined)
    return confined


def _record_removals(monkeypatch):
    """Replace the deletion hook by a recorder that deletes nothing."""
    removed = []
    monkeypatch.setattr(temp_scope, "_remove_entry",
                        lambda name, dir_fd, is_dir: removed.append(name))
    return removed


def _records(ledger):
    return [json.loads(line) for line in ledger.read_text().splitlines()]


def _default_env(monkeypatch, tmp_path):
    """Keep undeclared-scope tests inside pytest's isolated temporary tree."""
    monkeypatch.delenv("RP_TEMP_ROOT")
    monkeypatch.delenv("RP_TEMP_LEDGER")
    monkeypatch.delenv("RP_TEMP_DEFAULT", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    base = tmp_path / "xdg-state"
    monkeypatch.setenv("XDG_STATE_HOME", str(base))
    return base / "runtime-pack" / "temp"


def _refused(scope, ledger):
    with pytest.raises(TempScopeRefused):
        scope.close()
    assert scope.path.exists()
    assert _records(ledger)[-1]["event"] == "refused"


def test_create_and_close_append_durable_lifecycle_events(tmp_path):
    scope = OwnedTempScope()
    (scope.path / "payload").write_bytes(b"abc")
    expected_bytes = sum(path.stat().st_size for path in scope.path.iterdir() if path.is_file())
    scope.close()
    events = _records(Path(os.environ["RP_TEMP_LEDGER"]))
    assert [event["event"] for event in events] == ["create", "removing", "remove"]
    assert events[0]["scope_source"] == "declared"
    assert events[-1]["bytes"] == expected_bytes
    assert events[-1]["outcome"] == "removed"
    assert not scope.path.exists()


def test_constructor_attempts_close_after_scope_directory_was_created(monkeypatch):
    real_event = OwnedTempScope._event
    close_calls = []
    real_close_leaving = OwnedTempScope.close_leaving_residue

    def fail_create(self, event, **data):
        if event == "create":
            raise RuntimeError("injected create-record failure")
        return real_event(self, event, **data)

    def count_close(self):
        close_calls.append(self.path)
        return real_close_leaving(self)

    monkeypatch.setattr(OwnedTempScope, "_event", fail_create)
    monkeypatch.setattr(OwnedTempScope, "close_leaving_residue", count_close)
    with pytest.raises(TempScopeRefused):
        OwnedTempScope()
    assert len(close_calls) == 1
    assert _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]["event"] == "refused"


def test_close_records_inventory_and_durable_removing_before_any_removal(monkeypatch):
    scope = OwnedTempScope()
    payload = scope.path / "payload"
    payload.write_bytes(b"verified")
    ledger = Path(os.environ["RP_TEMP_LEDGER"])
    events = []
    first_call = []
    real_append = temp_scope._append
    real_remove = temp_scope._remove_entry

    def observe(path, record):
        events.append(record["event"])
        return real_append(path, record)

    def watch(name, dir_fd, is_dir):
        if not first_call:
            first_call.append(name)
            assert events[-1] == "removing"
            record = _records(ledger)[-1]
            assert record["inventory"]["files"] == 2
            assert record["inventory"]["entries"] == 2
            assert record["inventory"]["bytes"] >= len(b"verified")
            assert len(record["inventory"]["digest"]) == 64
            assert "paths" not in record["inventory"]
        return real_remove(name, dir_fd, is_dir)

    monkeypatch.setattr(temp_scope, "_append", observe)
    monkeypatch.setattr(temp_scope, "_remove_entry", watch)
    scope.close()
    assert first_call
    assert events == ["removing", "remove"]


def test_intent_append_failure_refuses_without_removal(monkeypatch):
    scope = OwnedTempScope()
    def fail_intent(_path, record):
        if record["event"] == "removing":
            raise OSError("ledger unavailable")
        return original(_path, record)
    original = temp_scope._append
    monkeypatch.setattr(temp_scope, "_append", fail_intent)
    removed = _record_removals(monkeypatch)
    with pytest.raises(TempScopeRefused):
        scope.close()
    assert not removed
    assert scope.path.is_dir()
    assert _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]["event"] == "refused"


def test_rmtree_failure_records_partial_and_raises_typed_refusal(monkeypatch):
    scope = OwnedTempScope()
    (scope.path / "payload").write_text("preserve")
    def partial(name, dir_fd, is_dir):
        raise OSError("injected mid-walk failure")
    monkeypatch.setattr(temp_scope, "_remove_entry", partial)
    with pytest.raises(TempScopeRefused):
        scope.close()
    events = _records(Path(os.environ["RP_TEMP_LEDGER"]))
    assert events[-1]["event"] == "partial"
    assert events[-1]["outcome"] == "partial-removal"


def test_interrupt_during_removal_is_reraised_as_keyboard_interrupt(monkeypatch):
    scope = OwnedTempScope()
    def interrupted(name, dir_fd, is_dir):
        raise KeyboardInterrupt
    monkeypatch.setattr(temp_scope, "_remove_entry", interrupted)
    with pytest.raises(KeyboardInterrupt):
        scope.close()
    events = _records(Path(os.environ["RP_TEMP_LEDGER"]))
    assert [event["event"] for event in events[-2:]] == ["partial", "closing"]
    assert events[-1]["outcome"] == "interrupted"
    assert scope.closed


def test_ledger_holds_counts_and_digest_while_a_refusal_keeps_the_full_inventory(monkeypatch):
    scope = OwnedTempScope()
    (scope.path / "unique-payload-name").write_text("x")
    ledger = Path(os.environ["RP_TEMP_LEDGER"])
    def partial(name, dir_fd, is_dir):
        raise OSError("injected mid-walk failure")
    monkeypatch.setattr(temp_scope, "_remove_entry", partial)
    with pytest.raises(TempScopeRefused):
        scope.close()
    assert "unique-payload-name" not in ledger.read_text()
    record = _records(ledger)[-1]
    inventory_file = Path(record["inventory_file"])
    assert inventory_file.parent == ledger.parent
    assert not str(inventory_file).startswith(str(scope.root))
    body = json.loads(inventory_file.read_text())
    assert body["complete"] is True
    assert "unique-payload-name" in [row["path"] for row in body["entries"]]
    removing = next(event for event in _records(ledger) if event["event"] == "removing")
    assert removing["inventory"]["entries"] == len(body["entries"])


def test_successful_removal_writes_no_inventory_file():
    scope = OwnedTempScope()
    (scope.path / "payload").write_text("x")
    scope.close()
    ledger = Path(os.environ["RP_TEMP_LEDGER"])
    assert [path.name for path in ledger.parent.iterdir() if "inventory" in path.name] == []


def test_keyboard_interrupt_during_close_records_closing(monkeypatch):
    scope = OwnedTempScope()
    real_append = temp_scope._append

    def interrupt_intent(path, record):
        if record["event"] == "removing":
            raise KeyboardInterrupt
        return real_append(path, record)

    monkeypatch.setattr(temp_scope, "_append", interrupt_intent)
    with pytest.raises(KeyboardInterrupt):
        scope.close()
    events = _records(Path(os.environ["RP_TEMP_LEDGER"]))
    assert [event["event"] for event in events[-2:]] == ["refused", "closing"]
    assert events[-1]["outcome"] == "interrupted"
    assert scope.path.is_dir()


def test_keep_mode_preserves_scope_and_records_kept():
    scope = OwnedTempScope()
    scope.close(keep=True)
    assert scope.path.is_dir()
    assert _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]["event"] == "kept"


def test_unclosed_scopes_reports_last_events_and_counts_malformed_without_touching_paths(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("\n".join(json.dumps(row) for row in (
        {"event": "create", "run_id": "removed", "path": "/never/open/removed"},
        {"event": "remove", "run_id": "removed", "path": "/never/open/removed", "outcome": "removed"},
        {"event": "create", "run_id": "refused", "path": "/never/open/refused"},
        {"event": "refused", "run_id": "refused", "path": "/never/open/refused",
         "outcome": "left-for-HITL", "reason": "blocked"},
        {"event": "create", "run_id": "partial", "path": "/never/open/partial"},
        {"event": "partial", "run_id": "partial", "path": "/never/open/partial",
         "outcome": "partial-removal", "reason": "interrupted"},
        {"event": "create", "run_id": "created", "path": "/never/open/created"},
    )) + "\nnot-json\n")
    ledger.write_bytes(ledger.read_bytes() + b"\xff\n")
    result = temp_scope.unclosed_scopes(ledger)
    assert result == [
        {"path": "/never/open/refused", "run_id": "refused", "last_event": "refused",
         "outcome": "left-for-HITL", "reason": "blocked"},
        {"path": "/never/open/partial", "run_id": "partial", "last_event": "partial",
         "outcome": "partial-removal", "reason": "interrupted"},
        {"path": "/never/open/created", "run_id": "created", "last_event": "create",
         "outcome": None, "reason": None},
    ]
    assert result.malformed_count == 2


def test_unclosed_scopes_merges_constructor_partial_and_rejects_bad_fields(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    path = "/never/open/constructor"
    rows = [
        {"event": "create", "run_id": "r1", "path": path},
        {"event": "partial", "path": path, "outcome": "creation-incomplete"},
        {"event": "create", "run_id": ["not", "hashable"], "path": "/bad1"},
        {"event": "create", "run_id": "bad", "path": ["not", "a", "path"]},
    ]
    ledger.write_bytes(("\n".join(json.dumps(row) for row in rows) + "\n").encode() + b'{"event":"create","path":"\xff"}\n')
    result = temp_scope.unclosed_scopes(ledger)
    assert result == [{"path": path, "run_id": None, "last_event": "partial",
                      "outcome": "creation-incomplete", "reason": None}]
    assert result.malformed_count == 3


def test_removal_flag_scan_tolerates_stat_without_st_flags(tmp_path, monkeypatch):
    scope = tmp_path / "scope"
    scope.mkdir()
    (scope / "entry").write_text("x")
    monkeypatch.setattr(temp_scope.stat, "UF_IMMUTABLE", 1, raising=False)
    original_lstat = Path.lstat

    def no_flags(path):
        info = original_lstat(path)
        if path.name == "entry":
            return SimpleNamespace(st_mode=info.st_mode)
        return info

    monkeypatch.setattr(Path, "lstat", no_flags)
    assert temp_scope._removal_flag_reason(scope, "EPERM: denied", "entry") == "EPERM: denied"


@pytest.mark.parametrize("interrupt", [KeyboardInterrupt, SystemExit])
def test_enrichment_interrupt_records_failure_and_inventory(tmp_path, monkeypatch, interrupt):
    scope = OwnedTempScope()
    (scope.path / "entry").write_text("payload")
    ledger = Path(os.environ["RP_TEMP_LEDGER"])

    def fail_remove(name, dir_fd, is_dir):
        raise PermissionError(1, "operation not permitted")

    def interrupt_enrichment(*args, **kwargs):
        raise interrupt("injected enrichment interruption")

    monkeypatch.setattr(temp_scope, "_remove_entry", fail_remove)
    monkeypatch.setattr(temp_scope, "_removal_flag_reason", interrupt_enrichment)
    with pytest.raises(interrupt, match="injected enrichment interruption"):
        scope.close()
    events = _records(ledger)
    assert events[-1]["event"] == "partial"
    assert events[-1]["inventory_file"]
    assert Path(events[-1]["inventory_file"]).is_file()
    assert scope.path.is_dir()


def test_removal_flag_candidates_skip_os_walk(tmp_path, monkeypatch):
    scope = tmp_path / "scope"
    scope.mkdir()
    (scope / "entry").write_text("x")
    monkeypatch.setattr(temp_scope.stat, "UF_IMMUTABLE", 1, raising=False)

    def forbidden_walk(*args, **kwargs):
        pytest.fail("candidate enrichment must not walk the scope")

    monkeypatch.setattr(os, "walk", forbidden_walk)
    assert temp_scope._removal_flag_reason(scope, "EPERM: denied", "entry") == "EPERM: denied"


def test_removal_flag_scan_does_not_follow_symlinked_scope_top(tmp_path, monkeypatch):
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "scope-link"
    link.symlink_to(target, target_is_directory=True)
    monkeypatch.setattr(temp_scope.stat, "UF_IMMUTABLE", 1, raising=False)

    def forbidden_walk(*args, **kwargs):
        pytest.fail("a symlinked scope top must not be walked")

    monkeypatch.setattr(os, "walk", forbidden_walk)
    assert temp_scope._removal_flag_reason(link, "EPERM: denied") == "EPERM: denied"


def test_removal_flag_scan_caps_entries_and_reports_truncation(tmp_path, monkeypatch):
    scope = tmp_path / "scope"
    scope.mkdir()
    names = [f"entry-{index}" for index in range(20)]
    monkeypatch.setattr(temp_scope.stat, "UF_IMMUTABLE", 1, raising=False)
    monkeypatch.setattr(temp_scope, "_REMOVAL_FLAG_SCAN_LIMIT", 3)
    monkeypatch.setattr(os, "walk", lambda *_args, **_kwargs: iter([(str(scope), [], names)]))
    original_lstat = Path.lstat
    inspected = []

    def count_lstat(path):
        if path != scope:
            inspected.append(path)
        return original_lstat(path)

    monkeypatch.setattr(Path, "lstat", count_lstat)
    reason = temp_scope._removal_flag_reason(scope, "EPERM: denied")
    assert reason == "EPERM: denied; removal flag scan truncated after 3 entries"
    assert len(inspected) <= 3


def test_removal_flag_reason_still_names_blocking_flag_and_entry(tmp_path, monkeypatch):
    scope = tmp_path / "scope"
    scope.mkdir()
    (scope / "entry").write_text("x")
    monkeypatch.setattr(temp_scope.stat, "UF_IMMUTABLE", 1, raising=False)
    original_lstat = Path.lstat

    def flagged(path):
        info = original_lstat(path)
        if path.name == "entry":
            return SimpleNamespace(st_mode=info.st_mode, st_flags=1)
        return info

    monkeypatch.setattr(Path, "lstat", flagged)
    assert temp_scope._removal_flag_reason(scope, "EPERM: denied", "entry") == (
        "EPERM: denied; removal-blocking flag UF_IMMUTABLE on entry entry")


@pytest.mark.parametrize("interrupt_stage", ["partial-event", "close"])
def test_constructor_cleanup_propagates_keyboard_interrupt_and_keeps_scope(
        monkeypatch, interrupt_stage):
    original_event = OwnedTempScope._event
    original_close = OwnedTempScope.close_leaving_residue
    captured = []
    removed = []
    close_attempts = []

    def fail_create(self, event, **data):
        if event == "create":
            captured.append(self.path)
            raise RuntimeError("injected constructor failure")
        if event == "partial" and interrupt_stage == "partial-event":
            raise KeyboardInterrupt("partial write interrupted")
        return original_event(self, event, **data)

    def observe_close(self):
        close_attempts.append(self.path)
        if interrupt_stage == "close":
            raise KeyboardInterrupt("cleanup interrupted")
        return original_close(self)

    monkeypatch.setattr(OwnedTempScope, "_event", fail_create)
    monkeypatch.setattr(OwnedTempScope, "close_leaving_residue", observe_close)
    monkeypatch.setattr(temp_scope, "_remove_entry",
                        lambda name, dir_fd, is_dir: removed.append(name))
    with pytest.raises(KeyboardInterrupt):
        OwnedTempScope()
    assert captured and captured[0].is_dir()
    assert close_attempts == captured
    assert not removed


@pytest.mark.parametrize("interrupt_stage", ["partial-event", "close"])
def test_constructor_cleanup_propagates_system_exit_and_keeps_scope(
        monkeypatch, interrupt_stage):
    original_event = OwnedTempScope._event
    captured = []
    removed = []
    close_attempts = []

    def fail_create(self, event, **data):
        if event == "create":
            captured.append(self.path)
            raise RuntimeError("injected constructor failure")
        if event == "partial" and interrupt_stage == "partial-event":
            raise SystemExit("partial write exited")
        return original_event(self, event, **data)

    def observe_close(self):
        close_attempts.append(self.path)
        if interrupt_stage == "close":
            raise SystemExit("cleanup exited")
        return None

    monkeypatch.setattr(OwnedTempScope, "_event", fail_create)
    monkeypatch.setattr(OwnedTempScope, "close_leaving_residue", observe_close)
    monkeypatch.setattr(temp_scope, "_remove_entry",
                        lambda name, dir_fd, is_dir: removed.append(name))
    with pytest.raises(SystemExit):
        OwnedTempScope()
    assert captured and captured[0].is_dir()
    assert close_attempts == captured
    assert not removed


def test_exception_close_enrichment_interrupt_records_plain_partial_and_inventory(monkeypatch):
    scope = OwnedTempScope()
    ledger = Path(os.environ["RP_TEMP_LEDGER"])

    def fail_purge(*args, **kwargs):
        raise RuntimeError("injected close runtime failure")

    def interrupt_enrichment(*args, **kwargs):
        raise KeyboardInterrupt("injected enrichment interruption")

    monkeypatch.setattr(OwnedTempScope, "_purge", fail_purge)
    monkeypatch.setattr(temp_scope, "_removal_flag_reason", interrupt_enrichment)
    with pytest.raises(KeyboardInterrupt, match="injected enrichment interruption"):
        scope.close()

    events = [event for event in _records(ledger) if event.get("path") == str(scope.path)]
    terminal = [event for event in events if event["event"] in {"remove", "remove-with-residual",
                                                                 "refused", "partial", "kept"}]
    assert len(terminal) == 1
    record = terminal[0]
    assert record["event"] == "partial"
    assert record["outcome"] == "partial-removal"
    assert record["reason"] == "RuntimeError: injected close runtime failure"
    assert record["inventory_file"]
    assert Path(record["inventory_file"]).is_file()
    assert scope.path.is_dir()


def test_swapped_inode_is_refused(tmp_path):
    scope = OwnedTempScope()
    original = scope.path.with_name(scope.path.name + "-original")
    scope.path.rename(original)
    scope.path.mkdir()
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


def test_scope_swap_with_copied_marker_is_refused(tmp_path):
    scope = OwnedTempScope()
    (scope.path / "payload").write_text("x")
    original = scope.path.with_name("original-scope")
    scope.path.rename(original)
    shutil.copytree(original, scope.path)
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


def test_root_identity_swap_is_refused(tmp_path):
    root = Path(os.environ["RP_TEMP_ROOT"])
    ledger = Path(os.environ["RP_TEMP_LEDGER"])
    scope = OwnedTempScope()
    moved = root.with_name("moved-root")
    root.rename(moved)
    root.mkdir(mode=0o700)
    moved_scope = moved / scope.path.name
    moved_scope.rename(scope.path)
    with pytest.raises(TempScopeRefused):
        scope.close()
    assert scope.path.exists()
    assert _records(ledger)[-1]["event"] == "refused"


def test_symlink_inside_scope_is_refused(tmp_path):
    scope = OwnedTempScope()
    (scope.path / "link").symlink_to(tmp_path, target_is_directory=True)
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


def test_registered_symlink_is_removed_without_following_target(monkeypatch, tmp_path):
    scope = OwnedTempScope()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("untouched")
    link = scope.path / ".git"
    link.symlink_to(outside, target_is_directory=True)
    scope.register_symlink(link)
    calls = []
    real = temp_scope._remove_entry

    def watch(name, dir_fd, is_dir):
        if name == ".git":
            calls.append(is_dir)
            assert stat.S_ISLNK(os.stat(name, dir_fd=dir_fd, follow_symlinks=False).st_mode)
        return real(name, dir_fd, is_dir)

    monkeypatch.setattr(temp_scope, "_remove_entry", watch)
    scope.close()
    assert calls == [False]
    assert (outside / "keep").read_text() == "untouched"


def test_real_fd_based_removal_never_follows_a_registered_symlink(tmp_path, real_remover):
    root = tmp_path / "owned-root"
    root.mkdir(mode=0o700)
    scope = OwnedTempScope(root=root, ledger=tmp_path / "ledger.jsonl")
    outside = tmp_path / "outside"
    (outside / ".git").mkdir(parents=True)
    (outside / ".git" / "config").write_text("[core]\n")
    (outside / "keep").write_text("safe")
    nested = scope.path / "sub"
    nested.mkdir()
    (nested / ".git").symlink_to(outside / ".git", target_is_directory=True)
    scope.register_symlink(nested / ".git")
    (scope.path / "file-link").symlink_to(outside / "keep")
    scope.register_symlink(scope.path / "file-link")
    (scope.path / "ordinary").write_text("scope-owned")
    scope.close()
    assert not scope.path.exists()
    assert list(root.iterdir()) == []
    assert (outside / "keep").read_text() == "safe"
    assert (outside / ".git" / "config").read_text() == "[core]\n"
    assert _records(tmp_path / "ledger.jsonl")[-1]["event"] == "remove"


def test_conftest_leaves_the_global_deleters_alone():
    assert shutil.rmtree is _IMPORT_TIME_RMTREE
    assert os.unlink is _IMPORT_TIME_UNLINK
    assert os.rmdir is _IMPORT_TIME_RMDIR
    assert temp_scope._remove_entry is not _IMPORT_TIME_REMOVE_ENTRY


def test_hardlink_to_external_file_is_refused(tmp_path):
    scope = OwnedTempScope()
    outside = tmp_path / "outside"
    outside.write_text("outside")
    os.link(outside, scope.path / "linked")
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


def test_nested_git_is_refused():
    scope = OwnedTempScope()
    (scope.path / ".git").mkdir()
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


@pytest.mark.parametrize("name", [".GIT", ".rp-evidence", ".rp-checkpoint", ".rp-backup",
                                   "AUTHORIZATION.JSON", "CHECKPOINT-1.MD", "foo.PATCH"])
@pytest.mark.parametrize("kind", ["file", "directory"])
def test_protected_marker_names_are_checked_before_file_type(tmp_path, name, kind):
    scope = OwnedTempScope()
    item = scope.path / name
    if kind == "directory":
        item.mkdir()
    else:
        item.write_bytes(b"x")
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


def test_generic_backup_and_checkpoint_directories_are_allowed():
    scope = OwnedTempScope()
    (scope.path / "backup").mkdir()
    (scope.path / "checkpoint").mkdir()
    scope.close()


def test_ledger_basename_is_protected_case_insensitively(tmp_path, monkeypatch):
    scope = OwnedTempScope()
    ledger = Path(os.environ["RP_TEMP_LEDGER"])
    name = ledger.name.swapcase()
    (scope.path / name).write_text("marker")
    _refused(scope, ledger)


def test_fifo_is_refused_without_opening(tmp_path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("FIFO unavailable")
    scope = OwnedTempScope()
    os.mkfifo(scope.path / "pipe")
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


def test_relative_root_is_refused(monkeypatch):
    with pytest.raises(TempScopeRefused, match="absolute"):
        OwnedTempScope(root="relative-root")


def test_close_refuses_when_descriptor_relative_removal_is_unsupported(monkeypatch):
    scope = OwnedTempScope()
    removed = _record_removals(monkeypatch)
    monkeypatch.setattr(temp_scope, "_fd_removal_supported", lambda: False)
    with pytest.raises(TempScopeRefused, match="descriptor-relative"):
        scope.close()
    assert not removed
    assert scope.path.exists()
    assert _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]["event"] == "refused"


def test_descriptor_relative_support_is_read_from_the_platform(monkeypatch):
    assert temp_scope._fd_removal_supported() is True
    for group in ("supports_dir_fd", "supports_fd", "supports_follow_symlinks"):
        with monkeypatch.context() as patch:
            patch.setattr(os, group, set())
            assert temp_scope._fd_removal_supported() is False


def test_close_fsyncs_ledger(monkeypatch):
    calls = []
    import fcntl
    full_sync = getattr(fcntl, "F_FULLFSYNC", None)
    if full_sync is not None:
        real_fcntl = fcntl.fcntl
        monkeypatch.setattr(fcntl, "fcntl", lambda fd, op, *a: (calls.append(op), real_fcntl(fd, op, *a))[1])
    else:
        real_fsync = temp_scope.os.fsync
        monkeypatch.setattr(temp_scope.os, "fsync", lambda fd: (calls.append("fsync"), real_fsync(fd))[1])
    scope = OwnedTempScope()
    scope.close()
    assert calls and (full_sync in calls if full_sync is not None else "fsync" in calls)


def test_every_ledger_record_is_synced_after_it_is_written(monkeypatch):
    ledger = Path(os.environ["RP_TEMP_LEDGER"])
    ledger.write_bytes(b"")
    seen = []
    real_sync = temp_scope._sync

    def observe(fd):
        info = os.fstat(fd)
        seen.append((stat.S_ISREG(info.st_mode), info.st_size))
        return real_sync(fd)

    monkeypatch.setattr(temp_scope, "_sync", observe)
    scope = OwnedTempScope()
    scope.close()
    assert [regular for regular, _ in seen] == [True, True, True]
    sizes = [size for _, size in seen]
    assert sizes == sorted(set(sizes))
    assert sizes[-1] == ledger.stat().st_size


def test_new_ledger_fsyncs_its_parent_directory(monkeypatch):
    calls = []
    real_sync = temp_scope._sync
    def observe(fd):
        calls.append(stat.S_ISDIR(os.fstat(fd).st_mode))
        return real_sync(fd)
    monkeypatch.setattr(temp_scope, "_sync", observe)
    scope = OwnedTempScope()
    assert True in calls
    scope.close()


def _stat_override(monkeypatch, name, **changes):
    """Make ``os.stat(name, dir_fd=...)`` report different values for one entry name."""
    real = os.stat

    def fake(path, *args, dir_fd=None, **kwargs):
        info = real(path, *args, dir_fd=dir_fd, **kwargs)
        if dir_fd is not None and path == name:
            values = {key: getattr(info, key) for key in dir(info) if key.startswith("st_")}
            values.update(changes(info) if callable(changes) else changes)
            return SimpleNamespace(**values)
        return info

    monkeypatch.setattr(temp_scope.os, "stat", fake)


def test_foreign_entry_owner_is_refused(monkeypatch):
    scope = OwnedTempScope()
    (scope.path / "foreign").write_text("x")
    _stat_override(monkeypatch, "foreign", st_uid=os.getuid() + 1)
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


def test_root_uid_is_rechecked_at_close(monkeypatch):
    scope = OwnedTempScope()
    uid = os.getuid()
    monkeypatch.setattr(temp_scope.os, "getuid", lambda: uid + 1)
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


def test_root_mode_is_rechecked_at_close():
    scope = OwnedTempScope()
    scope.root.chmod(0o777)
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


def test_entry_on_another_device_is_refused(monkeypatch):
    scope = OwnedTempScope()
    (scope.path / "other-device").write_text("x")
    _stat_override(monkeypatch, "other-device", st_dev=scope.identity[0] + 1)
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


def test_foreign_root_uid_is_refused_at_creation(monkeypatch):
    uid = os.getuid()
    monkeypatch.setattr(temp_scope.os, "getuid", lambda: uid + 1)
    with pytest.raises(TempScopeRefused, match="not owned"):
        OwnedTempScope()


def test_foreign_marker_is_refused():
    scope = OwnedTempScope()
    marker = scope.path / temp_scope.MARKER
    record = json.loads(marker.read_text())
    record["run_id"] = "another-run"
    marker.write_text(json.dumps(record))
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


def test_forked_process_cannot_close_parent_scope():
    if not hasattr(os, "fork"):
        pytest.skip("fork is unavailable")
    scope = OwnedTempScope()
    pid = os.fork()
    if pid == 0:
        try:
            scope.close()
        finally:
            os._exit(0)
    os.waitpid(pid, 0)
    assert scope.path.exists()
    assert _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]["event"] == "refused"
    scope.close()


@pytest.mark.parametrize("root_kind", ["symlink", "world-writable"])
def test_invalid_root_is_refused_and_ledgered(tmp_path, root_kind):
    root = tmp_path / "root"
    if root_kind == "symlink":
        root.symlink_to(tmp_path, target_is_directory=True)
    else:
        root.mkdir()
        root.chmod(0o777)
    ledger = Path(os.environ["RP_TEMP_LEDGER"])
    with pytest.raises(TempScopeRefused):
        OwnedTempScope(root=root)
    assert _records(ledger)[-1]["event"] == "refused"


def test_no_declared_root_is_refused_and_ledgered(monkeypatch):
    monkeypatch.delenv("RP_TEMP_ROOT")
    with pytest.raises(TempScopeRefused, match="RP_TEMP_ROOT.*declare both"):
        OwnedTempScope()
    assert _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]["event"] == "refused"


def test_no_declared_ledger_is_refused(monkeypatch):
    monkeypatch.delenv("RP_TEMP_LEDGER")
    with pytest.raises(TempScopeRefused, match="RP_TEMP_LEDGER.*declare both"):
        OwnedTempScope()


def test_default_scope_is_private_ledgered_and_closes_only_its_scope(tmp_path, monkeypatch):
    directory = _default_env(monkeypatch, tmp_path)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: pytest.fail("system temp fallback"))
    scope = OwnedTempScope()
    root = directory / "scopes"
    ledger = directory / "ledger.jsonl"
    assert scope.root == root
    assert scope.ledger == ledger
    assert scope.path.parent.resolve() == root.resolve()
    assert all(stat.S_IMODE(path.lstat().st_mode) == 0o700
               for path in (directory.parent, directory, root))
    assert stat.S_IMODE(ledger.lstat().st_mode) == 0o600
    assert _records(ledger)[0]["scope_source"] == "default"
    other = root / "unrelated"
    other.mkdir(mode=0o700)
    scope.close()
    assert not scope.path.exists()
    assert other.is_dir()
    assert [row["event"] for row in _records(ledger)] == ["create", "removing", "remove"]


def test_default_uses_home_when_xdg_state_is_unset(tmp_path, monkeypatch):
    _default_env(monkeypatch, tmp_path)
    monkeypatch.delenv("XDG_STATE_HOME")
    scope = OwnedTempScope()
    assert scope.root == tmp_path / "home" / ".local" / "state" / "runtime-pack" / "temp" / "scopes"
    scope.close()


def test_default_uses_home_when_xdg_state_is_empty(tmp_path, monkeypatch):
    _default_env(monkeypatch, tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", "")
    scope = OwnedTempScope()
    assert scope.root == tmp_path / "home" / ".local" / "state" / "runtime-pack" / "temp" / "scopes"
    scope.close()


def test_empty_declared_pair_refuses_without_default(tmp_path, monkeypatch):
    directory = _default_env(monkeypatch, tmp_path)
    monkeypatch.setenv("RP_TEMP_ROOT", "")
    monkeypatch.setenv("RP_TEMP_LEDGER", "")
    with pytest.raises(TempScopeRefused, match="no temporary root was declared"):
        OwnedTempScope()
    assert not directory.exists()


def test_empty_declared_root_records_refusal_in_declared_ledger(tmp_path, monkeypatch):
    _default_env(monkeypatch, tmp_path)
    ledger = tmp_path / "declared-ledger.jsonl"
    monkeypatch.setenv("RP_TEMP_ROOT", "")
    monkeypatch.setenv("RP_TEMP_LEDGER", str(ledger))
    with pytest.raises(TempScopeRefused, match="no temporary root was declared"):
        OwnedTempScope()
    assert _records(ledger)[-1]["reason"] == "no temporary root was declared"


def test_empty_declared_ledger_preserves_root_first_order(tmp_path, monkeypatch):
    _default_env(monkeypatch, tmp_path)
    monkeypatch.setenv("RP_TEMP_ROOT", str(tmp_path / "missing-root"))
    monkeypatch.setenv("RP_TEMP_LEDGER", "")
    with pytest.raises(TempScopeRefused, match="temporary root cannot be inspected"):
        OwnedTempScope()
    root = tmp_path / "declared-root"
    root.mkdir()
    monkeypatch.setenv("RP_TEMP_ROOT", str(root))
    with pytest.raises(TempScopeRefused, match="no temporary ledger was declared"):
        OwnedTempScope()


@pytest.mark.parametrize("present,missing", [("RP_TEMP_ROOT", "RP_TEMP_LEDGER"),
                                             ("RP_TEMP_LEDGER", "RP_TEMP_ROOT")])
def test_one_empty_declaration_refuses_as_half_pair(tmp_path, monkeypatch, present, missing):
    _default_env(monkeypatch, tmp_path)
    monkeypatch.setenv(present, "")
    with pytest.raises(TempScopeRefused, match=missing):
        OwnedTempScope()


def test_empty_constructor_arguments_are_declared(tmp_path, monkeypatch):
    _default_env(monkeypatch, tmp_path)
    with pytest.raises(TempScopeRefused, match="no temporary root was declared"):
        OwnedTempScope(root="", ledger="")
    with pytest.raises(TempScopeRefused, match="RP_TEMP_LEDGER"):
        OwnedTempScope(root="")
    with pytest.raises(TempScopeRefused, match="RP_TEMP_ROOT"):
        OwnedTempScope(ledger="")


def test_relative_home_refuses_when_xdg_state_is_unset(tmp_path, monkeypatch):
    _default_env(monkeypatch, tmp_path)
    monkeypatch.delenv("XDG_STATE_HOME")
    monkeypatch.setattr(Path, "home", lambda: Path("relative-home"))
    with pytest.raises(TempScopeRefused, match="home directory must be absolute"):
        OwnedTempScope()


def test_relative_xdg_state_refuses_without_creating_scope(tmp_path, monkeypatch):
    _default_env(monkeypatch, tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", "relative-state")
    with pytest.raises(TempScopeRefused, match="XDG_STATE_HOME must be absolute"):
        OwnedTempScope()
    assert not (tmp_path / "home" / ".local" / "state").exists()


def test_default_opt_out_restores_no_root_refusal(tmp_path, monkeypatch):
    directory = _default_env(monkeypatch, tmp_path)
    monkeypatch.setenv("RP_TEMP_DEFAULT", "0")
    with pytest.raises(TempScopeRefused, match="no temporary root was declared"):
        OwnedTempScope()
    assert not directory.exists()


def test_other_default_flag_values_allow_default(tmp_path, monkeypatch):
    _default_env(monkeypatch, tmp_path)
    monkeypatch.setenv("RP_TEMP_DEFAULT", "false")
    scope = OwnedTempScope()
    assert scope.scope_source == "default"
    scope.close()


def test_declared_pair_wins_over_default_opt_out(monkeypatch):
    monkeypatch.setenv("RP_TEMP_DEFAULT", "0")
    scope = OwnedTempScope()
    assert scope.scope_source == "declared"
    scope.close()


@pytest.mark.parametrize("provided,missing", [("root", "RP_TEMP_LEDGER"),
                                               ("ledger", "RP_TEMP_ROOT")])
def test_constructor_half_pair_refuses(tmp_path, monkeypatch, provided, missing):
    _default_env(monkeypatch, tmp_path)
    value = tmp_path / provided
    if provided == "root":
        value.mkdir()
    with pytest.raises(TempScopeRefused, match=missing):
        OwnedTempScope(**{provided: value})


def test_constructor_pair_overrides_declared_environment(tmp_path):
    root = tmp_path / "override-root"
    root.mkdir(mode=0o700)
    ledger = tmp_path / "override-ledger.jsonl"
    scope = OwnedTempScope(root=root, ledger=ledger)
    assert scope.root == root
    assert scope.ledger == ledger
    assert _records(ledger)[0]["scope_source"] == "declared"
    scope.close()


@pytest.mark.parametrize("kind", ["symlink", "group-writable", "group-readable"])
def test_unsafe_existing_default_scopes_refuses_without_chmod(tmp_path, monkeypatch, kind):
    directory = _default_env(monkeypatch, tmp_path)
    root = directory / "scopes"
    directory.mkdir(parents=True, mode=0o700)
    directory.parent.chmod(0o700)
    if kind == "symlink":
        root.symlink_to(tmp_path, target_is_directory=True)
    else:
        root.mkdir(mode=0o700)
        root.chmod(0o770 if kind == "group-writable" else 0o750)
    before = root.lstat().st_mode
    with pytest.raises(TempScopeRefused, match="scopes"):
        OwnedTempScope()
    assert root.lstat().st_mode == before
    assert not (directory / "ledger.jsonl").exists()


@pytest.mark.parametrize("name", ["runtime-pack", "temp"])
def test_unsafe_default_parent_refuses_without_chmod(tmp_path, monkeypatch, name):
    directory = _default_env(monkeypatch, tmp_path)
    base = directory.parent.parent
    base.mkdir(mode=0o700)
    parent = directory.parent
    parent.mkdir(mode=0o700)
    unsafe = parent if name == "runtime-pack" else directory
    if unsafe == directory:
        unsafe.mkdir(mode=0o700)
    unsafe.chmod(0o755)
    with pytest.raises(TempScopeRefused, match=name):
        OwnedTempScope()
    assert stat.S_IMODE(unsafe.lstat().st_mode) == 0o755
    assert not (directory / "ledger.jsonl").exists()


def test_default_ledger_symlink_refuses_without_writing_target(tmp_path, monkeypatch):
    directory = _default_env(monkeypatch, tmp_path)
    directory.mkdir(parents=True, mode=0o700)
    directory.parent.chmod(0o700)
    target = tmp_path / "target"
    target.write_text("untouched")
    (directory / "ledger.jsonl").symlink_to(target)
    with pytest.raises(TempScopeRefused, match="ledger.*regular file"):
        OwnedTempScope()
    assert target.read_text() == "untouched"
    assert list((directory / "scopes").iterdir()) == []


def test_default_existing_ledger_permissions_refuse_without_chmod(tmp_path, monkeypatch):
    directory = _default_env(monkeypatch, tmp_path)
    directory.mkdir(parents=True, mode=0o700)
    directory.parent.chmod(0o700)
    ledger = directory / "ledger.jsonl"
    ledger.write_text("untouched")
    ledger.chmod(0o640)
    with pytest.raises(TempScopeRefused, match="ledger.*group or other"):
        OwnedTempScope()
    assert ledger.read_text() == "untouched"
    assert stat.S_IMODE(ledger.lstat().st_mode) == 0o640


def test_default_existing_ledger_foreign_owner_refuses(tmp_path, monkeypatch):
    directory = _default_env(monkeypatch, tmp_path)
    directory.mkdir(parents=True, mode=0o700)
    directory.parent.chmod(0o700)
    ledger = directory / "ledger.jsonl"
    ledger.write_text("untouched")
    ledger.chmod(0o600)
    original = Path.lstat

    def foreign_owner(path):
        info = original(path)
        if path == ledger:
            return SimpleNamespace(st_mode=info.st_mode, st_uid=os.getuid() + 1)
        return info

    monkeypatch.setattr(Path, "lstat", foreign_owner)
    with pytest.raises(TempScopeRefused, match="ledger.*not owned"):
        OwnedTempScope()
    assert ledger.read_text() == "untouched"


def test_default_directory_creation_tolerates_concurrent_mkdir(tmp_path, monkeypatch):
    directory = _default_env(monkeypatch, tmp_path)
    original = os.mkdir
    raced = []

    def mkdir(path, *args, **kwargs):
        if path == "temp" and kwargs.get("dir_fd") is not None and not raced:
            raced.append(True)
            original(path, *args, **kwargs)
            raise FileExistsError(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(temp_scope.os, "mkdir", mkdir)
    scope = OwnedTempScope()
    assert raced
    assert scope.root == directory / "scopes"
    scope.close()


@pytest.mark.parametrize("mode", [0o770, 0o707])
def test_writable_default_state_base_refuses(tmp_path, monkeypatch, mode):
    directory = _default_env(monkeypatch, tmp_path)
    base = directory.parent.parent
    base.mkdir()
    base.chmod(mode)
    with pytest.raises(TempScopeRefused, match="state base.*writable"):
        OwnedTempScope()
    assert not directory.exists()


def test_foreign_owned_default_state_base_refuses(tmp_path, monkeypatch):
    directory = _default_env(monkeypatch, tmp_path)
    base = directory.parent.parent
    base.mkdir()
    original = Path.lstat

    def foreign(path):
        info = original(path)
        if path == base:
            return SimpleNamespace(st_mode=info.st_mode, st_uid=os.getuid() + 1)
        return info

    monkeypatch.setattr(Path, "lstat", foreign)
    with pytest.raises(TempScopeRefused, match="state base.*not owned"):
        OwnedTempScope()


@pytest.mark.parametrize("sticky", [False, True])
def test_writable_default_ancestor_requires_sticky_bit(tmp_path, monkeypatch, sticky):
    _default_env(monkeypatch, tmp_path)
    ancestor = tmp_path / "writable-ancestor"
    ancestor.mkdir()
    ancestor.chmod(0o1777 if sticky else 0o777)
    monkeypatch.setenv("XDG_STATE_HOME", str(ancestor / "state"))
    if sticky:
        scope = OwnedTempScope()
        assert scope.root == ancestor / "state" / "runtime-pack" / "temp" / "scopes"
        scope.close()
    else:
        with pytest.raises(TempScopeRefused, match="writable-ancestor.*sticky bit"):
            OwnedTempScope()


def test_foreign_owned_default_ancestor_refuses(tmp_path, monkeypatch):
    _default_env(monkeypatch, tmp_path)
    ancestor = tmp_path / "foreign-ancestor"
    ancestor.mkdir()
    monkeypatch.setenv("XDG_STATE_HOME", str(ancestor / "state"))
    original = os.lstat

    def foreign(path, *args, **kwargs):
        info = original(path, *args, **kwargs)
        if os.fspath(path) == str(ancestor):
            return SimpleNamespace(st_mode=info.st_mode, st_uid=os.getuid() + 1)
        return info

    monkeypatch.setattr(os, "lstat", foreign)
    with pytest.raises(TempScopeRefused, match="foreign-ancestor.*root or the current uid"):
        OwnedTempScope()
    assert not (ancestor / "state" / "runtime-pack").exists()


def test_root_owned_sticky_world_writable_ancestor_passes(tmp_path, monkeypatch):
    _default_env(monkeypatch, tmp_path)
    ancestor = tmp_path / "root-sticky"
    ancestor.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_STATE_HOME", str(ancestor / "state"))
    original = os.lstat

    def root_sticky(path, *args, **kwargs):
        info = original(path, *args, **kwargs)
        if os.fspath(path) == str(ancestor):
            return SimpleNamespace(st_mode=stat.S_IFDIR | 0o1777, st_uid=0,
                                   st_dev=info.st_dev, st_ino=info.st_ino)
        return info

    monkeypatch.setattr(os, "lstat", root_sticky)
    scope = OwnedTempScope()
    assert scope.root == ancestor / "state" / "runtime-pack" / "temp" / "scopes"
    scope.close()


def test_symlinked_state_ancestor_is_resolved_before_ownership_walk(tmp_path, monkeypatch):
    _default_env(monkeypatch, tmp_path)
    actual = tmp_path / "actual"
    actual.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(actual, target_is_directory=True)
    monkeypatch.setenv("XDG_STATE_HOME", str(alias / "state"))
    scope = OwnedTempScope()
    assert scope.root == actual / "state" / "runtime-pack" / "temp" / "scopes"
    scope.close()


def test_ancestor_swap_after_resolution_is_refused(tmp_path, monkeypatch):
    _default_env(monkeypatch, tmp_path)
    ancestor = tmp_path / "swap-ancestor"
    (ancestor / "state").mkdir(parents=True)
    alternate = tmp_path / "alternate"
    alternate.mkdir()
    monkeypatch.setenv("XDG_STATE_HOME", str(ancestor / "state"))
    original = temp_scope.resolve_scope_location

    def swap(*args, **kwargs):
        location = original(*args, **kwargs)
        ancestor.rename(tmp_path / "displaced-ancestor")
        ancestor.symlink_to(alternate, target_is_directory=True)
        return location

    monkeypatch.setattr(temp_scope, "resolve_scope_location", swap)
    with pytest.raises(TempScopeRefused, match="swap-ancestor.*real directory"):
        OwnedTempScope()
    assert not (alternate / "state").exists()


@pytest.mark.parametrize("name", ["runtime-pack", "temp"])
def test_foreign_owned_default_intermediate_refuses(tmp_path, monkeypatch, name):
    directory = _default_env(monkeypatch, tmp_path)
    directory.mkdir(parents=True, mode=0o700)
    directory.parent.chmod(0o700)
    target = directory.parent if name == "runtime-pack" else directory
    inode = target.stat().st_ino
    _fstat_override(monkeypatch, inode, st_uid=os.getuid() + 1)
    with pytest.raises(TempScopeRefused, match=name + ".*not owned"):
        OwnedTempScope()
    assert not (directory / "ledger.jsonl").exists()


@pytest.mark.parametrize("change", ["mode", "owner"])
def test_default_ledger_rechecked_after_open_before_write(tmp_path, monkeypatch, change):
    directory = _default_env(monkeypatch, tmp_path)
    directory.mkdir(parents=True, mode=0o700)
    directory.parent.chmod(0o700)
    ledger = directory / "ledger.jsonl"
    ledger.write_text("untouched")
    ledger.chmod(0o600)
    inode = ledger.stat().st_ino
    altered = {"st_mode": stat.S_IFREG | 0o660} if change == "mode" else {"st_uid": os.getuid() + 1}
    _fstat_override(monkeypatch, inode, **altered)
    with pytest.raises(TempScopeRefused, match="creation failed"):
        OwnedTempScope()
    assert ledger.read_text() == "untouched"


def test_default_ancestor_swap_cannot_redirect_scope_creation(tmp_path, monkeypatch):
    directory = _default_env(monkeypatch, tmp_path)
    outside = tmp_path / "outside"
    (outside / "temp" / "scopes").mkdir(parents=True)
    original = os.mkdir
    swapped = []

    def swap(path, *args, **kwargs):
        if str(path).startswith("rp-temp-") and kwargs.get("dir_fd") is not None and not swapped:
            swapped.append(True)
            (directory.parent).rename(directory.parent.parent / "displaced-runtime-pack")
            directory.parent.symlink_to(outside, target_is_directory=True)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(temp_scope.os, "mkdir", swap)
    with pytest.raises(TempScopeRefused, match="default temporary root changed"):
        OwnedTempScope()
    assert swapped
    assert list((outside / "temp" / "scopes").iterdir()) == []
    assert any((directory.parent.parent / "displaced-runtime-pack" / "temp" / "scopes").iterdir())


def _insert_symlink_at_first_creation(monkeypatch, link, target, *, nth=1):
    """Plant ``link`` -> ``target`` just before the ``nth`` creation step."""
    original = os.mkdir
    calls = []

    def mkdir(path, *args, **kwargs):
        calls.append(path)
        if len(calls) == nth:
            link.symlink_to(target, target_is_directory=True)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(temp_scope.os, "mkdir", mkdir)
    return calls


def test_symlink_inserted_at_missing_state_ancestor_is_refused_without_following(tmp_path, monkeypatch):
    _default_env(monkeypatch, tmp_path)
    slot = tmp_path / "slot"
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setenv("XDG_STATE_HOME", str(slot / "state"))
    calls = _insert_symlink_at_first_creation(monkeypatch, slot, outside)
    with pytest.raises(TempScopeRefused):
        OwnedTempScope()
    assert calls and slot.is_symlink()
    assert list(outside.iterdir()) == []


def test_symlink_inserted_below_a_created_state_ancestor_is_refused_without_following(tmp_path, monkeypatch):
    _default_env(monkeypatch, tmp_path)
    slot = tmp_path / "slot"
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setenv("XDG_STATE_HOME", str(slot / "mid" / "state"))
    calls = _insert_symlink_at_first_creation(monkeypatch, slot / "mid", outside, nth=2)
    with pytest.raises(TempScopeRefused):
        OwnedTempScope()
    assert len(calls) >= 2 and (slot / "mid").is_symlink()
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize("change", ["owner", "mode"])
def test_default_scope_leaf_owner_and_mode_are_checked_on_the_opened_descriptor(tmp_path, monkeypatch, change):
    directory = _default_env(monkeypatch, tmp_path)
    real_open = os.open
    real_fstat = os.fstat
    leaves = []

    def tracking_open(path, *args, **kwargs):
        descriptor = real_open(path, *args, **kwargs)
        if str(path).startswith("rp-temp-") and kwargs.get("dir_fd") is not None:
            leaves.append(descriptor)
        return descriptor

    def fake_fstat(descriptor):
        info = real_fstat(descriptor)
        if descriptor not in leaves:
            return info
        values = {key: getattr(info, key) for key in dir(info) if key.startswith("st_")}
        if change == "owner":
            values["st_uid"] = os.getuid() + 1
        else:
            values["st_mode"] = stat.S_IFDIR | 0o770
        return SimpleNamespace(**values)

    monkeypatch.setattr(temp_scope.os, "open", tracking_open)
    monkeypatch.setattr(temp_scope.os, "fstat", fake_fstat)
    with pytest.raises(TempScopeRefused, match="default temporary scope .* is unsafe"):
        OwnedTempScope()
    assert leaves
    assert not any((directory / "scopes").glob("*/" + temp_scope.MARKER))


def test_default_scope_leaf_swap_before_marker_is_refused(tmp_path, monkeypatch):
    directory = _default_env(monkeypatch, tmp_path)
    original = OwnedTempScope._identity
    displaced = []

    def swap(path):
        if not displaced:
            old = directory / "scopes" / "displaced-leaf"
            path.rename(old)
            path.mkdir(mode=0o700)
            displaced.append(old)
        return original(path)

    monkeypatch.setattr(OwnedTempScope, "_identity", staticmethod(swap))
    with pytest.raises(TempScopeRefused, match="identity changed before marker"):
        OwnedTempScope()
    assert displaced and not (displaced[0] / temp_scope.MARKER).exists()
    assert not any(path.name == temp_scope.MARKER for path in (directory / "scopes").rglob(temp_scope.MARKER))
    assert any(row.get("outcome") == "creation-incomplete" for row in _records(directory / "ledger.jsonl"))


def test_default_removed_scope_reports_unrecorded_terminal_event(tmp_path, monkeypatch, real_remover):
    directory = _default_env(monkeypatch, tmp_path)
    scope = OwnedTempScope()
    original = OwnedTempScope._purge

    def purge_then_refuse(self, *args):
        original(self, *args)
        monkeypatch.setattr(temp_scope, "_open_default_chain",
                            lambda root: (_ for _ in ()).throw(TempScopeRefused("chain changed")))

    monkeypatch.setattr(OwnedTempScope, "_purge", purge_then_refuse)
    with pytest.raises(TempScopeRefused, match="removed but its terminal ledger record") as caught:
        scope.close()
    assert str(scope.path) in str(caught.value)
    assert not scope.path.exists()
    assert _records(directory / "ledger.jsonl")[-1]["event"] == "removing"


def test_creation_ledger_failure_records_orphan_scope(monkeypatch):
    original = temp_scope._append
    def fail_create(path, record):
        if record.get("event") == "create":
            raise OSError("injected create append failure")
        return original(path, record)
    monkeypatch.setattr(temp_scope, "_append", fail_create)
    with pytest.raises(TempScopeRefused, match="creation failed"):
        OwnedTempScope()
    events = _records(Path(os.environ["RP_TEMP_LEDGER"]))
    assert [event["event"] for event in events[-2:]] == ["partial", "refused"]
    assert Path(events[-1]["path"]).is_dir()


def test_identity_failure_after_mkdtemp_records_creation_incomplete(tmp_path, monkeypatch):
    root = tmp_path / "scopes"
    root.mkdir()
    ledger = tmp_path / "ledger.jsonl"
    created = []
    original = OwnedTempScope._identity

    def fail_identity(path):
        if path.name.startswith("o3-"):
            created.append(path)
            raise OSError("injected identity failure")
        return original(path)

    monkeypatch.setattr(OwnedTempScope, "_identity", staticmethod(fail_identity))
    with pytest.raises(OSError, match="injected identity failure"):
        OwnedTempScope(root=root, ledger=ledger, prefix="o3-")
    assert len(created) == 1 and created[0].is_dir()
    assert any(row["event"] == "partial" and row.get("outcome") == "creation-incomplete"
               and row.get("path") == str(created[0]) for row in _records(ledger))


@pytest.mark.parametrize("failure", ["leaf-open", "root-identity"])
def test_default_leaf_failure_records_creation_incomplete(tmp_path, monkeypatch, failure):
    directory = _default_env(monkeypatch, tmp_path)
    root = directory / "scopes"
    original_open = temp_scope.os.open
    original_root_path = temp_scope._root_path

    def fail_open(path, flags, *args, **kwargs):
        if failure == "leaf-open" and isinstance(path, str) and path.startswith("default-scope-"):
            raise OSError("injected leaf open failure")
        return original_open(path, flags, *args, **kwargs)

    def fail_root_path(path):
        if failure == "root-identity" and Path(path) == root and list(root.glob("default-scope-*")):
            raise OSError("injected root identity failure")
        return original_root_path(path)

    monkeypatch.setattr(temp_scope.os, "open", fail_open)
    monkeypatch.setattr(temp_scope, "_root_path", fail_root_path)
    with pytest.raises((OSError, TempScopeRefused), match="injected .* failure"):
        OwnedTempScope(prefix="default-scope-")
    leaves = list(root.glob("default-scope-*"))
    assert len(leaves) == 1 and leaves[0].is_dir()
    assert any(row["event"] == "partial" and row.get("outcome") == "creation-incomplete"
               and row.get("path") == str(leaves[0]) for row in _records(directory / "ledger.jsonl"))


def test_evidence_and_capacity_temp_writes_stay_under_scope(tmp_path, monkeypatch):
    seen = []
    real = temp_scope._remove_entry

    def watch(name, dir_fd, is_dir):
        if name.startswith("rp-"):
            seen.append(name)
        return real(name, dir_fd, is_dir)

    monkeypatch.setattr(temp_scope, "_remove_entry", watch)
    source = tmp_path / "source"
    source.write_bytes(b"payload")
    store = tmp_path / "evidence"
    evidence_put.put(store, source)
    pool = capacity.Pool(pool_id="p", remaining=10, unit="requests", observed_at="2026-09-03T04:00:00Z")
    record = tmp_path / "CAPACITY.json"
    capacity_record.write(record, pools=[pool], reserve=None, written_by="test", now=1789000000.0)
    assert len(seen) == 2
    assert record.is_file()
    assert len(list(store.iterdir())) == 1


@pytest.mark.parametrize("same_filesystem", [True, False])
@pytest.mark.parametrize("writer", ["evidence", "capacity"])
def test_publish_failures_keep_temporary_file_on_both_filesystem_paths(
        tmp_path, monkeypatch, writer, same_filesystem):
    class OsProxy:
        def __init__(self, real):
            self.real = real
        def __getattr__(self, name):
            return getattr(self.real, name)
        def stat(self, path, *args, **kwargs):
            result = self.real.stat(path, *args, **kwargs)
            if not same_filesystem and Path(path).name.startswith("rp-"):
                return SimpleNamespace(**{key: getattr(result, key) for key in dir(result)
                                          if key.startswith("st_")} | {"st_dev": result.st_dev + 1})
            return result
        def rename(self, *args, **kwargs):
            raise OSError("injected rename failure")
        def replace(self, *args, **kwargs):
            raise OSError("injected replace failure")

    proxy = OsProxy(os)
    if writer == "evidence":
        monkeypatch.setattr(evidence_put, "os", proxy)
        source = tmp_path / "source"
        source.write_bytes(b"value")
        destination = tmp_path / "evidence"
        with pytest.raises(Exception):
            evidence_put.put(destination, source)
        expected_location = destination if not same_filesystem else Path(os.environ["RP_TEMP_ROOT"])
        assert list(expected_location.rglob(".*.tmp-*"))
        events = _records(Path(os.environ["RP_TEMP_LEDGER"]))
        assert any(event["event"] == "kept-after-failure"
                   and event.get("location") == ("owned-scope" if same_filesystem
                                                   else "destination-directory")
                   for event in events)
        if same_filesystem:
            assert any(event["event"] == "kept" for event in events)
    else:
        monkeypatch.setattr(capacity_record, "os", proxy)
        destination = tmp_path / "CAPACITY.json"
        pool = capacity.Pool(pool_id="p", remaining=10, unit="requests",
                             observed_at="2026-09-03T04:00:00Z")
        with pytest.raises(Exception):
            capacity_record.write(destination, pools=[pool], reserve=None,
                                  written_by="test", now=1789000000.0)
        expected_location = destination.parent if not same_filesystem else Path(os.environ["RP_TEMP_ROOT"])
        assert list(expected_location.rglob("*tmp*"))
        events = _records(Path(os.environ["RP_TEMP_LEDGER"]))
        assert any(event["event"] == "kept-after-failure"
                   and event.get("location") == ("owned-scope" if same_filesystem
                                                   else "destination-directory")
                   for event in events)
        if same_filesystem:
            assert any(event["event"] == "kept" for event in events)


def test_gitread_refuses_before_build_when_temp_root_is_undeclared(monkeypatch):
    monkeypatch.delenv("RP_TEMP_ROOT")
    monkeypatch.setattr(sterile, "build", lambda *a, **k: pytest.fail("build must not run"))
    with pytest.raises(Exception, match="declared owned temporary scope"):
        gitread._run("/uninspected/repository", "rev-parse", "HEAD")


def test_sterile_closes_scope_when_build_refuses(tmp_path, monkeypatch):
    monkeypatch.setattr(sterile, "build_git_directory",
                        lambda *a, **k: (_ for _ in ()).throw(gitread.GitRefusal("fake refusal")))
    with pytest.raises(gitread.GitRefusal):
        sterile.build(tmp_path)
    events = _records(Path(os.environ["RP_TEMP_LEDGER"]))
    run_id = next(event["run_id"] for event in events if event["event"] == "create")
    assert any(event["event"] == "remove" and event.get("run_id") == run_id for event in events)


def test_gitread_closes_barrier_scope_after_fake_local_read(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import subprocess

    subject = tmp_path / "repo"
    subject.mkdir()
    gitdir = tmp_path / "gitdir"
    gitdir.mkdir()
    discarded = []
    monkeypatch.setattr(gitread, "_uses_local_backend", lambda *a: True)
    monkeypatch.setattr(sterile, "where_is", lambda *a: {
        "gitdir": str(gitdir), "common": str(gitdir), "linked_worktree": False})
    monkeypatch.setattr(gitread, "has_gitlinks", lambda *a, **k: False)
    monkeypatch.setattr(sterile, "build", lambda *a, **k: SimpleNamespace(
        cwd=subject, scratch=tmp_path / "scratch", gitdir=gitdir, worktree=None,
        environment={"GIT_DIR": str(gitdir)},
        discard=lambda: discarded.append(True)))
    monkeypatch.setattr(gitread, "_launch_local", lambda *a, **k:
                        subprocess.CompletedProcess(["git"], 0, stdout="", stderr=""))
    ledger = Path(os.environ["RP_TEMP_LEDGER"])
    before = len(_records(ledger)) if ledger.exists() else 0
    assert gitread._run(subject, "rev-parse", "HEAD") == ""
    events = _records(ledger)[before:]
    barrier = next(event for event in events if event["event"] == "create")
    assert discarded == [True]
    assert any(event["event"] == "remove" and event.get("run_id") == barrier["run_id"]
               for event in events)


@pytest.mark.parametrize("dangling_git", [False, True])
def test_gitread_closes_barrier_when_subject_location_refuses(tmp_path, monkeypatch, dangling_git):
    subject = tmp_path / "repo"
    if dangling_git:
        subject.mkdir()
        (subject / ".git").symlink_to(tmp_path / "missing-gitdir", target_is_directory=True)
    monkeypatch.setattr(gitread, "_uses_local_backend", lambda *a: True)
    original_where_is = sterile.where_is
    refusals = []

    def record_refusal(path):
        try:
            return original_where_is(path)
        except GitRefusal as exc:
            refusals.append(exc)
            raise

    monkeypatch.setattr(sterile, "where_is", record_refusal)
    ledger = Path(os.environ["RP_TEMP_LEDGER"])
    before = len(_records(ledger)) if ledger.exists() else 0
    with pytest.raises(GitRefusal) as raised:
        gitread._run(subject, "rev-parse", "HEAD")
    assert len(refusals) == 1
    assert raised.value is refusals[0]
    assert type(raised.value) is GitRefusal
    events = _records(ledger)[before:]
    created = next(event for event in events
                   if event["event"] == "create" and Path(event["path"]).name.startswith("rp-gitread-barrier-"))
    run_events = [event for event in events if event.get("run_id") == created["run_id"]]
    assert run_events[0]["event"] == "create"
    terminal = {"remove", "remove-with-residual", "removed-unrecorded", "refused", "partial", "kept"}
    terminal_events = [event["event"] for event in run_events if event["event"] in terminal]
    assert terminal_events == ["remove"]


def test_gitread_removes_barrier_when_subject_location_raises_oserror(tmp_path, monkeypatch):
    subject = tmp_path / "repo"
    subject.mkdir()
    monkeypatch.setattr(gitread, "_uses_local_backend", lambda *a: True)
    monkeypatch.setattr(gitread, "has_gitlinks", lambda *a, **k: False)
    boom = OSError("boom")

    def fail_where_is(path):
        raise boom

    monkeypatch.setattr(sterile, "where_is", fail_where_is)
    ledger = Path(os.environ["RP_TEMP_LEDGER"])
    before = len(_records(ledger)) if ledger.exists() else 0
    with pytest.raises(OSError) as raised:
        gitread._run(subject, "rev-parse", "HEAD")
    assert raised.value is boom
    events = _records(ledger)[before:]
    created = next(event for event in events
                   if event["event"] == "create" and Path(event["path"]).name.startswith("rp-gitread-barrier-"))
    run_events = [event for event in events if event.get("run_id") == created["run_id"]]
    assert run_events[0]["event"] == "create"
    assert [event["event"] for event in run_events if event["event"] in {"remove", "remove-with-residual", "removed-unrecorded", "refused", "partial", "kept"}] == ["remove"]


def test_temp_scope_uses_no_dynamic_imports():
    tree = ast.parse(Path(temp_scope.__file__).read_text(encoding="utf-8"))
    assert not any(isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                   and node.func.id == "__import__" for node in ast.walk(tree))
    assert not any(isinstance(node, ast.Attribute) and node.attr == "import_module"
                   for node in ast.walk(tree))


def test_sterile_discard_uses_the_scope_checked_removal(tmp_path, monkeypatch):
    calls = []
    real = temp_scope._remove_entry

    def watch(name, dir_fd, is_dir):
        if name.startswith("rp-sterile-"):
            calls.append(name)
        return real(name, dir_fd, is_dir)

    monkeypatch.setattr(temp_scope, "_remove_entry", watch)
    def fake_git_directory(subject, into, **kwargs):
        into.mkdir()
        return into, "head", True

    monkeypatch.setattr(sterile, "build_git_directory", fake_git_directory)
    monkeypatch.setattr(sterile, "_is_bare", lambda subject: True)
    monkeypatch.setattr(sterile, "_environment", lambda *args, **kwargs: {})
    monkeypatch.setattr(sterile, "_refresh_constructed_index", lambda *args, **kwargs: None)
    monkeypatch.setattr(sterile, "_confirm_head", lambda *args, **kwargs: None)
    read = sterile.build(tmp_path)
    read.discard()
    assert calls == [read.scratch.name]
    assert not read.scratch.exists()


def test_sterile_nested_repository_registers_git_link_and_closes_scope(tmp_path, monkeypatch):
    source = tmp_path / "outer"
    (source / "nested" / ".git").mkdir(parents=True)
    (source / "tracked.txt").write_text("outer")
    built = []
    def fake_build_git_directory(subject, into, **kwargs):
        into.mkdir(parents=True, exist_ok=True)
        built.append(Path(into))
        return Path(into), "head", True
    monkeypatch.setattr(sterile, "build_git_directory", fake_build_git_directory)
    monkeypatch.setattr(sterile, "_is_bare", lambda subject: False)
    monkeypatch.setattr(sterile, "_refresh_constructed_index", lambda *a, **k: None)
    monkeypatch.setattr(sterile, "_confirm_head", lambda *a, **k: None)
    read = sterile.build(source)
    dot_git = read.worktree / "nested" / ".git"
    assert dot_git.is_symlink()
    assert "view/nested/.git" in read.scope._registered_symlinks
    assert any(event["event"] == "symlink-registered"
               for event in _records(Path(os.environ["RP_TEMP_LEDGER"]))
               if event.get("run_id") == read.scope.run_id)
    read.discard()
    assert not read.scratch.exists()


def _deleter_calls(source):
    banned = {"rmtree", "unlink", "remove", "rmdir", "TemporaryDirectory"}
    tree = ast.parse(source)
    aliases = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name in banned:
                    aliases.add(alias.asname or alias.name)
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = node.func
        symbol = callee.attr if isinstance(callee, ast.Attribute) else callee.id if isinstance(callee, ast.Name) else ""
        if symbol in banned or symbol in aliases or (
            symbol == "getattr" and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant) and node.args[1].value in banned
        ):
            found.append((symbol, node.lineno))
    return found


def test_ast_guard_rejects_getattr_aliases_and_from_imports():
    samples = [
        'import os\ngetattr(os, "unlink")(path)',
        'import os as operation_system\ngetattr(operation_system, "remove")(path)',
        'from shutil import rmtree as purge\npurge(path)',
        'from os import unlink as erase\nerase(path)',
        'import shutil as cleanup\ncleanup.rmtree(path)',
    ]
    for source in samples:
        assert _deleter_calls(source)


def test_retrofitted_modules_have_no_direct_deleters():
    tools = Path(__file__).resolve().parents[1]
    for name in ("gitread.py", "sterile.py", "evidence_put.py", "capacity_record.py"):
        found = _deleter_calls((tools / name).read_text())
        assert found == [], (name, found)


def _registered_git_link(scope, outside):
    nested = scope.path / "sub"
    nested.mkdir()
    link = nested / ".git"
    link.symlink_to(outside, target_is_directory=True)
    scope.register_symlink(link)
    return link


@pytest.mark.parametrize("replacement", ["directory", "gitdir-file"])
def test_registered_git_symlink_replaced_by_a_real_git_is_refused(tmp_path, monkeypatch, replacement):
    outside = tmp_path / "outside"
    outside.mkdir()
    scope = OwnedTempScope()
    link = _registered_git_link(scope, outside)
    link.rename(scope.root / "displaced-link")
    if replacement == "directory":
        link.mkdir()
        (link / "config").write_text("[core]\n")
    else:
        link.write_text("gitdir: ../elsewhere/.git/worktrees/x\n")
    removed = _record_removals(monkeypatch)
    with pytest.raises(TempScopeRefused, match="protected marker"):
        scope.close()
    assert not removed
    assert link.exists()
    assert _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]["event"] == "refused"


@pytest.mark.parametrize("change", ["retargeted", "same-target-new-inode"])
def test_registered_symlink_that_is_not_the_registered_link_is_refused(tmp_path, monkeypatch, change):
    outside = tmp_path / "outside"
    outside.mkdir()
    scope = OwnedTempScope()
    link = _registered_git_link(scope, outside)
    original_target = os.readlink(link)
    link.rename(scope.root / "displaced-link")
    link.symlink_to(original_target if change == "same-target-new-inode" else "/",
                    target_is_directory=True)
    removed = _record_removals(monkeypatch)
    with pytest.raises(TempScopeRefused):
        scope.close()
    assert not removed


def test_registered_git_symlink_alone_is_removed(tmp_path, monkeypatch):
    scope = OwnedTempScope()
    _registered_git_link(scope, tmp_path)
    removed = _record_removals(monkeypatch)
    scope.close()
    assert ".git" in removed


def test_a_file_planted_after_the_intent_record_is_never_handed_to_the_remover(monkeypatch):
    scope = OwnedTempScope()
    (scope.path / "kept-dir").mkdir()
    removed = _record_removals(monkeypatch)
    _after_intent(monkeypatch, lambda: ((scope.path / "planted.txt").write_text("x"),
                                        (scope.path / "kept-dir" / "planted-inner").write_text("x")))
    scope.close()
    assert "planted.txt" not in removed and "planted-inner" not in removed
    assert sorted(removed) == sorted(["kept-dir", temp_scope.MARKER, scope.path.name])


def test_a_directory_swapped_inside_the_scope_is_never_entered_by_the_remover(tmp_path, monkeypatch):
    scope = OwnedTempScope()
    sub = scope.path / "sub"
    sub.mkdir()
    (sub / "inner").write_text("original")
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "precious").write_text("keep")
    removed = _record_removals(monkeypatch)
    _after_intent(monkeypatch, lambda: (sub.rename(scope.root / "displaced-sub"), victim.rename(sub)))
    with pytest.raises(TempScopeRefused, match="changed after verification"):
        scope.close()
    assert "precious" not in removed and "inner" not in removed and "sub" not in removed
    event = _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]
    assert event["event"] == "partial" and event["outcome"] == "partial-removal"


def test_register_symlink_refuses_escapes_and_paths_through_symlinks(tmp_path):
    scope = OwnedTempScope()
    outside_link = scope.path.parent / "outside-link"
    outside_link.symlink_to(tmp_path)
    (scope.path / "x").mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "inner").symlink_to(tmp_path)
    (scope.path / "dirlink").symlink_to(elsewhere, target_is_directory=True)
    (scope.path / "plain").write_text("x")
    for candidate in (scope.path / "x" / ".." / ".." / "outside-link", outside_link,
                      scope.path / "dirlink" / "inner", scope.path / "plain",
                      scope.path / "missing", scope.path):
        with pytest.raises(TempScopeRefused):
            scope.register_symlink(candidate)
    assert scope._registered_symlinks == {}


def _scope_with_copy(*names):
    """A scope whose ``view`` directory was filled with copies and then sealed."""
    scope = OwnedTempScope()
    view = scope.path / "view"
    view.mkdir()
    for name in names:
        (view / name).write_text("copied from a subject")
    scope.seal_copied_tree(view)
    return scope, view


MARKER_NAMES = ["fix.patch", "CHECKPOINT-PAUSED.md", "AUTHORIZATION.json", "ledger.jsonl",
                ".rp-evidence", ".rp-checkpoint", ".rp-backup"]


@pytest.mark.parametrize("name", MARKER_NAMES)
def test_name_markers_are_exempt_for_sealed_entries_only(monkeypatch, name):
    scope, view = _scope_with_copy(name)
    removed = _record_removals(monkeypatch)
    scope.close()
    assert name in removed
    outside = OwnedTempScope()
    (outside.path / name).write_text("not a copy")
    _refused(outside, Path(os.environ["RP_TEMP_LEDGER"]))


@pytest.mark.parametrize("name", MARKER_NAMES)
def test_an_entry_created_in_the_view_after_the_seal_is_not_exempt(name):
    scope, view = _scope_with_copy("ordinary.txt")
    (view / name).write_text("created after the seal")
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


def test_an_old_marker_file_moved_into_the_sealed_view_is_refused(tmp_path):
    old = tmp_path / "CHECKPOINT-OLD.md"
    old.write_text("an old record")
    os.utime(old, (1, 1))
    scope, view = _scope_with_copy("ordinary.txt")
    old.rename(view / "CHECKPOINT-OLD.md")
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


def test_a_patch_file_with_changed_mode_moved_into_the_sealed_view_is_refused(tmp_path):
    patch = tmp_path / "series.patch"
    patch.write_text("diff")
    patch.chmod(0o600)
    scope, view = _scope_with_copy("ordinary.txt")
    patch.rename(view / "series.patch")
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


def test_a_sealed_name_replaced_by_another_file_is_no_longer_exempt():
    scope, view = _scope_with_copy("fix.patch")
    (view / "fix.patch").rename(scope.root / "displaced.patch")
    (view / "fix.patch").write_text("a different file with the sealed name")
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


def test_the_live_ledger_moved_into_the_sealed_view_is_refused_and_kept():
    ledger = Path(os.environ["RP_TEMP_LEDGER"])
    scope, view = _scope_with_copy("ordinary.txt")
    ledger.rename(view / "ordinary-looking.txt")
    with pytest.raises(TempScopeRefused, match="ledger"):
        scope.close()
    assert (view / "ordinary-looking.txt").is_file()
    assert scope.path.is_dir()


def test_a_second_name_for_the_live_ledger_is_refused_as_the_ledger():
    ledger = Path(os.environ["RP_TEMP_LEDGER"])
    scope, view = _scope_with_copy("ordinary.txt")
    os.link(ledger, view / "ordinary-looking.txt")
    with pytest.raises(TempScopeRefused, match="live ledger"):
        scope.close()
    assert ledger.is_file()


def test_a_replaced_ledger_is_refused():
    ledger = Path(os.environ["RP_TEMP_LEDGER"])
    scope = OwnedTempScope()
    ledger.rename(ledger.with_name("moved-ledger.jsonl"))
    ledger.write_text("")
    with pytest.raises(TempScopeRefused, match="ledger identity changed"):
        scope.close()


@pytest.mark.parametrize("kind", ["directory", "gitdir-file"])
def test_a_real_git_is_refused_even_in_the_sealed_view(kind):
    scope = OwnedTempScope()
    view = scope.path / "view"
    (view / "sub").mkdir(parents=True)
    if kind == "directory":
        (view / "sub" / ".git").mkdir()
    else:
        (view / "sub" / ".git").write_text("gitdir: elsewhere\n")
    scope.seal_copied_tree(view)
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


def test_a_sealed_view_still_refuses_hardlinks_symlinks_and_special_files(tmp_path):
    outside = tmp_path / "outside"
    outside.write_text("x")
    for build in (lambda view: os.link(outside, view / "linked"),
                  lambda view: (view / "link").symlink_to(tmp_path),
                  lambda view: os.mkfifo(view / "pipe")):
        scope = OwnedTempScope()
        view = scope.path / "view"
        view.mkdir()
        build(view)
        scope.seal_copied_tree(view)
        _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


@pytest.mark.parametrize("change", ["owner", "device"])
def test_a_sealed_view_still_refuses_foreign_owner_and_other_device(monkeypatch, change):
    scope, view = _scope_with_copy("entry")
    if change == "owner":
        _stat_override(monkeypatch, "entry", st_uid=os.getuid() + 1)
    else:
        _stat_override(monkeypatch, "entry", st_dev=scope.identity[0] + 1)
    _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))


def test_the_seal_is_recorded_with_a_count_and_digest():
    scope, view = _scope_with_copy("a.txt", "b.txt")
    event = [row for row in _records(Path(os.environ["RP_TEMP_LEDGER"])) if row["event"] == "tree-sealed"][-1]
    assert event["tree"] == "view" and event["entries"] == 3 and len(event["digest"]) == 64
    assert sorted(scope._sealed) == ["view", "view/a.txt", "view/b.txt"]


def test_seal_refuses_what_is_not_an_existing_directory_inside_the_scope(tmp_path):
    scope = OwnedTempScope()
    (scope.path / "file").write_text("x")
    (scope.path / "link").symlink_to(tmp_path, target_is_directory=True)
    (scope.path / "dir").mkdir()
    for candidate in (scope.path / "file", scope.path / "link", tmp_path, scope.path / "missing",
                      scope.path / "dir" / ".." / ".." / "x", scope.path):
        with pytest.raises(TempScopeRefused):
            scope.seal_copied_tree(candidate)
    assert scope._sealed == {}


def test_seal_refuses_a_root_on_another_device(monkeypatch):
    scope = OwnedTempScope()
    view = scope.path / "view"
    view.mkdir()
    real = os.fstat
    inode = view.stat().st_ino

    def other_device(descriptor):
        info = real(descriptor)
        if info.st_ino == inode:
            values = {key: getattr(info, key) for key in dir(info) if key.startswith("st_")}
            values["st_dev"] = info.st_dev + 1
            return SimpleNamespace(**values)
        return info

    monkeypatch.setattr(temp_scope.os, "fstat", other_device)
    with pytest.raises(TempScopeRefused, match="different filesystem"):
        scope.seal_copied_tree(view)
    assert scope._sealed == {}


def test_marker_fifo_is_refused_without_being_opened(monkeypatch):
    if not hasattr(os, "mkfifo"):
        pytest.skip("FIFO unavailable")
    scope = OwnedTempScope()
    marker = scope.path / temp_scope.MARKER
    marker.rename(marker.with_name("marker.orig"))
    os.mkfifo(marker)
    opened = []
    real_open = os.open
    monkeypatch.setattr(temp_scope.os, "open", lambda path, *a, **k: (
        opened.append(str(path)), real_open(path, *a, **k))[1])

    def hung(*_):
        pytest.fail("close() blocked on the marker")

    previous = signal.signal(signal.SIGALRM, hung)
    signal.alarm(5)
    try:
        _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    assert not [path for path in opened if path.endswith(temp_scope.MARKER)]


def _hand_made_repository(path):
    git = path / ".git"
    (git / "objects" / "info").mkdir(parents=True)
    (git / "objects" / "pack").mkdir()
    (git / "refs" / "heads").mkdir(parents=True)
    (git / "HEAD").write_text("ref: refs/heads/main\n")
    (git / "config").write_text("[core]\n\trepositoryformatversion = 0\n\tbare = false\n")
    (git / "refs" / "heads" / "main").write_text("0" * 39 + "1\n")
    (path / "README.md").write_text("readme\n")


@pytest.fixture
def faked_git(monkeypatch):
    """Everything in a read runs except the launch of Git itself."""
    def forbidden(*args, **kwargs):
        raise AssertionError("a real process was started")

    state = SimpleNamespace(reads=[], hook=None)

    def launch(*args, read, **kwargs):
        state.reads.append(read)
        if state.hook is not None:
            state.hook(read)
        return subprocess.CompletedProcess(["git"], 0, stdout="ANSWER\n", stderr="")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(sterile, "_refresh_constructed_index", lambda *a, **k: None)
    monkeypatch.setattr(sterile, "_confirm_head", lambda *a, **k: None)
    monkeypatch.setattr(gitread, "has_gitlinks", lambda *a, **k: False)
    monkeypatch.setattr(gitread, "_launch_local", launch)
    return state


def _nested_subject(tmp_path):
    subject = tmp_path / "subject"
    subject.mkdir()
    _hand_made_repository(subject)
    (subject / "sub").mkdir()
    _hand_made_repository(subject / "sub")
    return subject


def _scopes_left(ledger_root):
    return [path.name for path in ledger_root.iterdir() if not path.name.startswith("quarantined-")]


@pytest.mark.parametrize("name", ["fix.patch", "CHECKPOINT-PAUSED.md", "AUTHORIZATION.json", "ledger.jsonl"])
def test_nested_repository_read_returns_its_answer_and_removes_its_scratch(tmp_path, faked_git, name):
    subject = _nested_subject(tmp_path)
    (subject / "docs").mkdir()
    (subject / "docs" / name).write_text("belongs to the subject\n")
    (subject / name).write_text("belongs to the subject\n")
    assert gitread._run(subject, "status", "--porcelain") == "ANSWER\n"
    assert faked_git.reads[0].worktree.name == "view"
    events = _records(Path(os.environ["RP_TEMP_LEDGER"]))
    assert [event["event"] for event in events].count("create") == 2
    assert [event["event"] for event in events].count("remove") == 2
    assert not [event for event in events if event["event"] in ("refused", "partial")]
    assert _scopes_left(Path(os.environ["RP_TEMP_ROOT"])) == []


def test_nested_repository_read_registers_and_removes_subject_symlinks(tmp_path, faked_git):
    subject = _nested_subject(tmp_path)
    os.symlink("README.md", subject / "file-link")
    (subject / "d").mkdir()
    os.symlink("d", subject / "dir-link")
    assert gitread._run(subject, "status", "--porcelain") == "ANSWER\n"
    events = _records(Path(os.environ["RP_TEMP_LEDGER"]))
    links = sorted(event["link"] for event in events if event["event"] == "symlink-registered")
    assert links == ["view/dir-link", "view/file-link", "view/sub/.git"]
    assert [event["event"] for event in events].count("remove") == 2
    assert _scopes_left(Path(os.environ["RP_TEMP_ROOT"])) == []


def test_a_cleanup_refusal_leaves_the_residue_and_still_returns_the_answer(tmp_path, faked_git):
    subject = _nested_subject(tmp_path)
    external = tmp_path / "external"
    external.write_text("outside")
    faked_git.hook = lambda read: os.link(external, read.worktree / "linked")
    assert gitread._run(subject, "status", "--porcelain") == "ANSWER\n"
    events = _records(Path(os.environ["RP_TEMP_LEDGER"]))
    refused = [event for event in events if event["event"] == "refused"]
    assert len(refused) == 1 and "hard-linked" in refused[0]["reason"]
    assert [event["event"] for event in events].count("remove") == 1
    left = _scopes_left(Path(os.environ["RP_TEMP_ROOT"]))
    assert len(left) == 1 and left[0].startswith("rp-sterile-")
    assert external.read_text() == "outside"


def test_a_ledger_failure_at_cleanup_never_fails_the_read(tmp_path, faked_git, monkeypatch):
    subject = _nested_subject(tmp_path)
    real_append = temp_scope._append

    def refuse_intent(path, record):
        if record["event"] == "removing":
            raise OSError("ledger unavailable")
        return real_append(path, record)

    monkeypatch.setattr(temp_scope, "_append", refuse_intent)
    assert gitread._run(subject, "status", "--porcelain") == "ANSWER\n"
    events = _records(Path(os.environ["RP_TEMP_LEDGER"]))
    assert [event["event"] for event in events].count("refused") == 2
    assert len(_scopes_left(Path(os.environ["RP_TEMP_ROOT"]))) == 2


def test_sterile_discard_refusal_is_recorded_and_does_not_raise(tmp_path, monkeypatch):
    monkeypatch.setattr(sterile, "build_git_directory", lambda subject, into, **k: (into.mkdir() or into, "head", True))
    monkeypatch.setattr(sterile, "_is_bare", lambda subject: True)
    monkeypatch.setattr(sterile, "_environment", lambda *a, **k: {})
    monkeypatch.setattr(sterile, "_refresh_constructed_index", lambda *a, **k: None)
    monkeypatch.setattr(sterile, "_confirm_head", lambda *a, **k: None)
    read = sterile.build(tmp_path)
    (read.scratch / ".git").mkdir()
    assert isinstance(read.discard_outcome(), TempScopeRefused)
    assert read.scratch.is_dir()
    assert _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]["event"] == "refused"


def test_gitread_converts_a_scope_error_from_sterile_setup_into_a_refusal(tmp_path, monkeypatch):
    gitdir = tmp_path / "gitdir"
    gitdir.mkdir()
    monkeypatch.setattr(sterile, "where_is", lambda *a: {
        "gitdir": str(gitdir), "common": str(gitdir), "linked_worktree": False})

    def no_scope(*args, **kwargs):
        raise TempScopeRefused("no scope")

    monkeypatch.setattr(sterile, "build", no_scope)
    with pytest.raises(GitRefusal, match="owned temporary scope"):
        gitread._run(tmp_path, "rev-parse", "HEAD")
    events = _records(Path(os.environ["RP_TEMP_LEDGER"]))
    assert [event["event"] for event in events] == ["create", "removing", "remove"]


def test_direct_sterile_build_without_a_root_raises_the_pack_refusal(tmp_path, monkeypatch):
    monkeypatch.delenv("RP_TEMP_ROOT")
    with pytest.raises(GitRefusal, match="owned temporary scope") as raised:
        sterile.build(tmp_path)
    assert isinstance(raised.value, HxError)


def _ledger_goes_read_only_after(monkeypatch, module, name):
    real = getattr(os, name)
    ledger = Path(os.environ["RP_TEMP_LEDGER"])

    def publish_then_lock(*args, **kwargs):
        real(*args, **kwargs)
        ledger.chmod(0o400)

    class Proxy:
        def __getattr__(self, attribute):
            return publish_then_lock if attribute == name else getattr(os, attribute)

    monkeypatch.setattr(module, "os", Proxy())
    return ledger


def test_evidence_ledger_failure_after_publish_says_the_data_was_written(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.write_bytes(b"payload")
    store = tmp_path / "evidence"
    ledger = _ledger_goes_read_only_after(monkeypatch, evidence_put, "rename")
    with pytest.raises(WrittenScopeNotClosed, match="was written") as raised:
        evidence_put.put(store, source)
    ledger.chmod(0o600)
    assert isinstance(raised.value, HxError)
    assert len(list(store.iterdir())) == 1


def test_capacity_ledger_failure_after_write_says_the_data_was_written(tmp_path, monkeypatch):
    pool = capacity.Pool(pool_id="p", remaining=10, unit="requests", observed_at="2026-09-03T04:00:00Z")
    record = tmp_path / "CAPACITY.json"
    ledger = _ledger_goes_read_only_after(monkeypatch, capacity_record, "replace")
    with pytest.raises(WrittenScopeNotClosed, match="was written") as raised:
        capacity_record.write(record, pools=[pool], reserve=None, written_by="test", now=1789000000.0)
    ledger.chmod(0o600)
    assert isinstance(raised.value, HxError)
    assert record.is_file()


@pytest.mark.parametrize("writer", ["evidence", "capacity"])
def test_interrupted_writer_records_a_closing_event_and_keeps_its_temporary_file(
        tmp_path, monkeypatch, writer):
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    class Proxy:
        def __getattr__(self, attribute):
            return interrupt if attribute in ("rename", "replace") else getattr(os, attribute)

    root = Path(os.environ["RP_TEMP_ROOT"])
    if writer == "evidence":
        source = tmp_path / "source"
        source.write_bytes(b"payload")
        monkeypatch.setattr(evidence_put, "os", Proxy())
        with pytest.raises(KeyboardInterrupt):
            evidence_put.put(tmp_path / "evidence", source)
    else:
        pool = capacity.Pool(pool_id="p", remaining=10, unit="requests", observed_at="2026-09-03T04:00:00Z")
        monkeypatch.setattr(capacity_record, "os", Proxy())
        with pytest.raises(KeyboardInterrupt):
            capacity_record.write(tmp_path / "CAPACITY.json", pools=[pool], reserve=None,
                                  written_by="test", now=1789000000.0)
    events = _records(Path(os.environ["RP_TEMP_LEDGER"]))
    assert [event["event"] for event in events][-2:] == ["closing", "kept"]
    assert events[-2]["outcome"] == "interrupted"
    assert list(root.rglob("*tmp*"))


def test_scope_has_no_lexical_containment_helper():
    assert not hasattr(OwnedTempScope, "contains")


@pytest.mark.parametrize("registered_git", [True, False])
def test_a_registered_link_whose_recorded_target_differs_is_refused(tmp_path, monkeypatch, registered_git):
    scope = OwnedTempScope()
    link = scope.path / (".git" if registered_git else "link")
    link.symlink_to(tmp_path, target_is_directory=True)
    scope.register_symlink(link)
    device, inode, _ = scope._registered_symlinks[link.name]
    scope._registered_symlinks[link.name] = (device, inode, "a-different-target")
    removed = _record_removals(monkeypatch)
    with pytest.raises(TempScopeRefused):
        scope.close()
    assert not removed


def test_an_unreadable_directory_inside_the_scope_is_refused_not_skipped(monkeypatch):
    scope = OwnedTempScope()
    hidden = scope.path / "hidden"
    hidden.mkdir()
    (hidden / ".git").mkdir()
    hidden.chmod(0o000)
    removed = _record_removals(monkeypatch)
    try:
        _refused(scope, Path(os.environ["RP_TEMP_LEDGER"]))
    finally:
        hidden.chmod(0o700)
    assert not removed




def _real_scope(tmp_path):
    root = tmp_path / "owned-root"
    root.mkdir(mode=0o700)
    ledger = tmp_path / "ledger.jsonl"
    scope = OwnedTempScope(root=root, ledger=ledger)
    (scope.path / "payload").write_text("x")
    (scope.path / "sub").mkdir()
    (scope.path / "sub" / "inner").write_text("y")
    return scope, root, ledger


def test_real_removal_empties_a_nested_scope_post_order(tmp_path, real_remover):
    scope, root, ledger = _real_scope(tmp_path)
    (scope.path / "sub" / "deeper").mkdir()
    (scope.path / "sub" / "deeper" / "leaf").write_text("z")
    scope.close()
    assert list(root.iterdir()) == []
    events = _records(ledger)
    assert events[-1]["event"] == "remove" and events[-1]["inventory"]["entries"] == 6


def test_real_removal_leaves_a_directory_renamed_into_the_scope_name_intact(tmp_path, monkeypatch, real_remover):
    scope, root, ledger = _real_scope(tmp_path)
    survivor = tmp_path / "survivor"
    (survivor / ".git").mkdir(parents=True)
    (survivor / "project-record.md").write_text("keep")
    _after_intent(monkeypatch, lambda: (scope.path.rename(root / "displaced"), survivor.rename(scope.path)))
    with pytest.raises(TempScopeRefused, match="no longer refers to the verified directory"):
        scope.close()
    assert (scope.path / "project-record.md").read_text() == "keep"
    assert (scope.path / ".git").is_dir()
    assert list((root / "displaced").iterdir()) == []
    assert _records(ledger)[-1]["event"] == "partial"


def test_real_removal_never_enters_a_directory_swapped_inside_the_scope(tmp_path, monkeypatch, real_remover):
    scope, root, ledger = _real_scope(tmp_path)
    victim = tmp_path / "victim"
    (victim / ".git").mkdir(parents=True)
    (victim / "precious").write_text("keep")
    sub = scope.path / "sub"
    _after_intent(monkeypatch, lambda: (sub.rename(root / "displaced-sub"), victim.rename(sub)))
    with pytest.raises(TempScopeRefused, match="changed after verification"):
        scope.close()
    assert (sub / "precious").read_text() == "keep" and (sub / ".git").is_dir()
    assert (root / "displaced-sub" / "inner").read_text() == "y"
    assert _records(ledger)[-1]["event"] == "partial"


def test_real_removal_never_removes_a_file_planted_after_verification(tmp_path, monkeypatch, real_remover):
    scope, root, ledger = _real_scope(tmp_path)
    _after_intent(monkeypatch, lambda: ((scope.path / "planted.txt").write_text("keep"),
                                        (scope.path / "sub" / "planted-inner").write_text("keep")))
    with pytest.raises(TempScopeRefused, match="not empty"):
        scope.close()
    assert (scope.path / "planted.txt").read_text() == "keep"
    assert (scope.path / "sub" / "planted-inner").read_text() == "keep"
    assert not (scope.path / "payload").exists() and not (scope.path / "sub" / "inner").exists()
    assert (scope.path / temp_scope.MARKER).is_file()
    assert _records(ledger)[-1]["event"] == "partial"


def test_real_removal_stops_at_a_file_replaced_after_verification(tmp_path, monkeypatch, real_remover):
    scope, root, ledger = _real_scope(tmp_path)
    payload = scope.path / "payload"

    def replace():
        payload.rename(root / "displaced-payload")
        payload.write_text("a different file")

    _after_intent(monkeypatch, replace)
    with pytest.raises(TempScopeRefused, match="changed after verification"):
        scope.close()
    assert payload.read_text() == "a different file"
    assert _records(ledger)[-1]["event"] == "partial"


def test_a_removal_that_completes_but_cannot_be_recorded_is_labelled_removed_unrecorded(monkeypatch):
    scope = OwnedTempScope()
    real_append = temp_scope._append

    def fail_outcome(path, record):
        if record["event"] == "remove":
            raise OSError("ledger full")
        return real_append(path, record)

    monkeypatch.setattr(temp_scope, "_append", fail_outcome)
    with pytest.raises(TempScopeRefused, match="removed-unrecorded"):
        scope.close()
    events = _records(Path(os.environ["RP_TEMP_LEDGER"]))
    assert events[-1]["event"] == "removed-unrecorded" and events[-1]["outcome"] == "removed-unrecorded"
    assert not scope.path.exists()
    assert "partial" not in [event["event"] for event in events]


def test_temp_scope_never_calls_rmtree_or_a_path_based_delete():
    source = (Path(temp_scope.__file__)).read_text()
    tree = ast.parse(source)
    assert "shutil" not in {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import)
                            for alias in node.names}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and isinstance(node.func.value, ast.Name) and node.func.value.id in ("os", "shutil") \
                and node.func.attr in ("unlink", "rmdir", "remove", "rmtree", "removedirs"):
            assert {keyword.arg for keyword in node.keywords} >= {"dir_fd"}, node.lineno


def test_real_removal_rechecks_a_directory_after_its_children_are_gone(tmp_path, monkeypatch, real_remover):
    scope, root, ledger = _real_scope(tmp_path)
    sub = scope.path / "sub"
    empty_victim = tmp_path / "empty-victim"
    empty_victim.mkdir()
    confined = temp_scope._remove_entry

    def swap_after_child(name, dir_fd, is_dir):
        confined(name, dir_fd, is_dir)
        if name == "inner":
            sub.rename(root / "displaced-sub")
            empty_victim.rename(sub)

    monkeypatch.setattr(temp_scope, "_remove_entry", swap_after_child)
    with pytest.raises(TempScopeRefused, match="changed after verification"):
        scope.close()
    assert sub.is_dir()
    assert _records(ledger)[-1]["event"] == "partial"


def test_a_directory_swapped_while_the_verification_walk_opens_it_is_refused(tmp_path, monkeypatch):
    scope = OwnedTempScope()
    sub = scope.path / "sub"
    sub.mkdir()
    victim = tmp_path / "victim"
    victim.mkdir()
    real_open = os.open
    swapped = []

    def swap_on_open(path, flags, *args, dir_fd=None, **kwargs):
        if path == "sub" and dir_fd is not None and not swapped:
            swapped.append(True)
            sub.rename(scope.root / "displaced-sub")
            victim.rename(sub)
        return real_open(path, flags, *args, dir_fd=dir_fd, **kwargs)

    monkeypatch.setattr(temp_scope.os, "open", swap_on_open)
    removed = _record_removals(monkeypatch)
    with pytest.raises(TempScopeRefused, match="changed while it was opened"):
        scope.close()
    assert not removed
    assert _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]["event"] == "refused"


def _fstat_override(monkeypatch, inode, **changes):
    """Make ``os.fstat`` report different values for the one inode."""
    real = os.fstat

    def fake(descriptor):
        info = real(descriptor)
        if info.st_ino == inode:
            values = {key: getattr(info, key) for key in dir(info) if key.startswith("st_")}
            values.update(changes)
            return SimpleNamespace(**values)
        return info

    monkeypatch.setattr(temp_scope.os, "fstat", fake)


def test_a_root_owned_by_another_uid_is_refused_at_close(monkeypatch):
    scope = OwnedTempScope()
    _fstat_override(monkeypatch, scope.root_identity[1], st_uid=os.getuid() + 1)
    with pytest.raises(TempScopeRefused, match="root owner or mode"):
        scope.close()
    assert scope.path.is_dir()


def test_a_scope_owned_by_another_uid_is_refused_at_close(monkeypatch):
    scope = OwnedTempScope()
    _fstat_override(monkeypatch, scope.identity[1], st_uid=os.getuid() + 1)
    with pytest.raises(TempScopeRefused, match="scope is not owned"):
        scope.close()
    assert scope.path.is_dir()


def test_a_scope_whose_descriptor_is_not_the_recorded_directory_is_refused(monkeypatch):
    scope = OwnedTempScope()
    _fstat_override(monkeypatch, scope.identity[1], st_ino=scope.identity[1] + 1)
    removed = _record_removals(monkeypatch)
    with pytest.raises(TempScopeRefused, match="scope path identity changed"):
        scope.close()
    assert not removed


def test_a_directory_swapped_while_the_remover_opens_it_is_never_entered(tmp_path, monkeypatch):
    scope = OwnedTempScope()
    sub = scope.path / "sub"
    sub.mkdir()
    (sub / "inner").write_text("original")
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "precious").write_text("keep")
    real_open = os.open
    swapped = []
    removing = []
    _after_intent(monkeypatch, lambda: removing.append(True))

    def swap_on_open(path, flags, *args, dir_fd=None, **kwargs):
        if path == "sub" and dir_fd is not None and removing and not swapped:
            swapped.append(True)
            sub.rename(scope.root / "displaced-sub")
            victim.rename(sub)
        return real_open(path, flags, *args, dir_fd=dir_fd, **kwargs)

    monkeypatch.setattr(temp_scope.os, "open", swap_on_open)
    removed = _record_removals(monkeypatch)
    with pytest.raises(TempScopeRefused, match="directory changed after verification"):
        scope.close()
    assert "precious" not in removed and "inner" not in removed
    assert _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]["event"] == "partial"


def test_seal_refuses_an_unreadable_directory_with_a_typed_refusal():
    scope = OwnedTempScope()
    view = scope.path / "view"
    (view / "hidden").mkdir(parents=True)
    (view / "hidden").chmod(0o000)
    try:
        with pytest.raises(TempScopeRefused):
            scope.seal_copied_tree(view)
    finally:
        (view / "hidden").chmod(0o700)
    assert scope._sealed == {}


def test_seal_converts_a_listing_failure_into_a_typed_refusal(monkeypatch):
    scope = OwnedTempScope()
    view = scope.path / "view"
    view.mkdir()

    def failing_scandir(descriptor):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(temp_scope.os, "scandir", failing_scandir)
    with pytest.raises(TempScopeRefused, match="could not inspect"):
        scope.seal_copied_tree(view)
    assert scope._sealed == {}


def _swap_before_removal(monkeypatch, target, action):
    """Run ``action`` once, immediately before the remover is called for ``target``."""
    real = temp_scope._remove_entry
    done = []

    def swapping(name, dir_fd, is_dir):
        if name == target and not done:
            done.append(True)
            action()
        return real(name, dir_fd, is_dir)

    monkeypatch.setattr(temp_scope, "_remove_entry", swapping)


def test_a_clean_removal_is_recorded_as_plain_remove():
    scope = OwnedTempScope()
    (scope.path / "payload").write_text("x")
    scope.close()
    event = _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]
    assert event["event"] == "remove" and event["outcome"] == "removed"
    assert "residual" not in event


def test_a_single_name_swap_that_removes_the_wrong_file_is_recorded_as_remove_with_residual(monkeypatch):
    scope = OwnedTempScope()
    payload = scope.path / "payload"
    payload.write_text("verified original")
    displaced = scope.root / "displaced-original"

    def swap():
        payload.rename(displaced)
        payload.write_text("a different file")

    _swap_before_removal(monkeypatch, "payload", swap)
    scope.close()
    events = _records(Path(os.environ["RP_TEMP_LEDGER"]))
    assert events[-1]["event"] == "remove-with-residual"
    assert events[-1]["outcome"] == "removed-with-residual"
    assert [row["path"] for row in events[-1]["residual"]] == [str(scope.path / "payload")]
    assert events[-1]["residual"][0]["now_at"].endswith("displaced-original")
    assert "remove" not in [event["event"] for event in events]
    assert displaced.read_text() == "verified original"
    assert not scope.path.exists()


def test_a_residual_where_the_original_left_the_root_is_not_seen(monkeypatch, tmp_path):
    scope = OwnedTempScope()
    payload = scope.path / "payload"
    payload.write_text("verified original")
    elsewhere = tmp_path / "outside-the-root"

    def swap():
        payload.rename(elsewhere)
        payload.write_text("a different file")

    _swap_before_removal(monkeypatch, "payload", swap)
    scope.close()
    assert _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]["event"] == "remove"
    assert elsewhere.read_text() == "verified original"


def test_a_file_swapped_before_it_is_pinned_stops_the_removal(monkeypatch):
    scope = OwnedTempScope()
    payload = scope.path / "payload"
    payload.write_text("verified original")
    real_open = os.open
    swapped = []
    armed = []
    _after_intent(monkeypatch, lambda: armed.append(True))

    def swap_on_open(path, flags, *args, dir_fd=None, **kwargs):
        if path == "payload" and dir_fd is not None and armed and not swapped:
            swapped.append(True)
            payload.rename(scope.root / "displaced-original")
            payload.write_text("a different file")
        return real_open(path, flags, *args, dir_fd=dir_fd, **kwargs)

    monkeypatch.setattr(temp_scope.os, "open", swap_on_open)
    removed = _record_removals(monkeypatch)
    with pytest.raises(TempScopeRefused, match="changed after verification"):
        scope.close()
    assert "payload" not in removed
    assert payload.read_text() == "a different file"
    assert _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]["event"] == "partial"


def test_a_file_that_cannot_be_pinned_is_counted_as_unchecked():
    scope = OwnedTempScope()
    locked = scope.path / "locked"
    locked.write_text("x")
    locked.chmod(0o000)
    try:
        scope.close()
    finally:
        pass
    event = _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]
    assert event["event"] == "remove" and event["unchecked_files"] == 1


def test_a_registered_symlink_replaced_after_verification_is_not_removed(tmp_path, monkeypatch):
    scope = OwnedTempScope()
    link = scope.path / "link"
    link.symlink_to(tmp_path, target_is_directory=True)
    scope.register_symlink(link)
    removed = _record_removals(monkeypatch)
    _after_intent(monkeypatch, lambda: (link.rename(scope.root / "displaced-link"),
                                        link.symlink_to(tmp_path / "elsewhere")))
    with pytest.raises(TempScopeRefused, match="changed after verification"):
        scope.close()
    assert "link" not in removed
    assert os.readlink(link) == str(tmp_path / "elsewhere")
    assert _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]["event"] == "partial"


def _swap_before_pin(monkeypatch, scope, action):
    """Run ``action`` once, after the intent record and just before the pin opens ``payload``."""
    real_open = os.open
    armed = []
    done = []
    opened = []
    _after_intent(monkeypatch, lambda: armed.append(True))

    def swapping(path, flags, *args, dir_fd=None, **kwargs):
        if path == "payload" and dir_fd is not None and armed and not done:
            done.append(True)
            action()
            opened.append(flags)
        descriptor = real_open(path, flags, *args, dir_fd=dir_fd, **kwargs)
        if path == "payload" and dir_fd is not None and armed:
            opened.append(os.fstat(descriptor).st_ino)
        return descriptor

    monkeypatch.setattr(temp_scope.os, "open", swapping)
    return opened


def test_a_fifo_swapped_in_before_the_pin_is_refused_without_blocking(monkeypatch):
    if not hasattr(os, "mkfifo"):
        pytest.skip("FIFO unavailable")
    scope = OwnedTempScope()
    payload = scope.path / "payload"
    payload.write_text("verified original")

    def swap():
        payload.rename(scope.root / "displaced-original")
        os.mkfifo(payload)

    _swap_before_pin(monkeypatch, scope, swap)
    removed = _record_removals(monkeypatch)

    def hung(*_):
        pytest.fail("the pin blocked on a swapped-in FIFO")

    previous = signal.signal(signal.SIGALRM, hung)
    signal.alarm(5)
    try:
        with pytest.raises(TempScopeRefused, match="changed after verification"):
            scope.close()
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    assert "payload" not in removed
    assert stat.S_ISFIFO(payload.lstat().st_mode)
    assert _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]["event"] == "partial"


def test_a_symlink_swapped_in_before_the_pin_is_never_followed(monkeypatch, tmp_path):
    scope = OwnedTempScope()
    payload = scope.path / "payload"
    payload.write_text("verified original")
    target = tmp_path / "target"
    target.write_text("must never be opened")

    def swap():
        payload.rename(scope.root / "displaced-original")
        payload.symlink_to(target)

    opened = _swap_before_pin(monkeypatch, scope, swap)
    removed = _record_removals(monkeypatch)
    with pytest.raises(TempScopeRefused, match="replaced before it could be pinned"):
        scope.close()
    assert opened and opened[0] & os.O_NOFOLLOW
    assert target.stat().st_ino not in opened[1:]
    assert "payload" not in removed
    assert payload.is_symlink()
    assert _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]["event"] == "partial"


@pytest.mark.parametrize("code", ["ELOOP", "ENXIO", "EOPNOTSUPP", "ENOENT"])
def test_a_pin_error_that_proves_a_swap_stops_the_close(monkeypatch, code):
    import errno
    scope = OwnedTempScope()
    (scope.path / "payload").write_text("x")
    real_open = os.open
    armed = []
    _after_intent(monkeypatch, lambda: armed.append(True))

    def failing(path, flags, *args, dir_fd=None, **kwargs):
        if path == "payload" and dir_fd is not None and armed:
            raise OSError(getattr(errno, code), "injected")
        return real_open(path, flags, *args, dir_fd=dir_fd, **kwargs)

    monkeypatch.setattr(temp_scope.os, "open", failing)
    removed = _record_removals(monkeypatch)
    with pytest.raises(TempScopeRefused, match="replaced before it could be pinned"):
        scope.close()
    assert "payload" not in removed
    assert _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]["event"] == "partial"


def test_a_pin_error_that_proves_nothing_is_counted_and_the_removal_goes_on(monkeypatch):
    import errno
    scope = OwnedTempScope()
    (scope.path / "payload").write_text("x")
    real_open = os.open
    armed = []
    _after_intent(monkeypatch, lambda: armed.append(True))

    def failing(path, flags, *args, dir_fd=None, **kwargs):
        if path == "payload" and dir_fd is not None and armed:
            raise OSError(errno.EACCES, "injected")
        return real_open(path, flags, *args, dir_fd=dir_fd, **kwargs)

    monkeypatch.setattr(temp_scope.os, "open", failing)
    scope.close()
    assert not scope.path.exists()
    event = _records(Path(os.environ["RP_TEMP_LEDGER"]))[-1]
    assert event["event"] == "remove" and event["unchecked_files"] == 1
