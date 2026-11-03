"""Put ``tools/`` on the import path so tests can ``import gitread`` and friends.

Deliberately not the kernel's conftest: the toolbelt is required to run with
plain ``python3 -m pytest tools/tests/`` and no installed package, so the only
thing this does is make the sibling ``tools/`` directory importable.
"""

import os
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(scope="session")
def _owned_scope_base(tmp_path_factory):
    """Keep all declared roots and ledgers outside each test's tmp_path."""
    base = tmp_path_factory.getbasetemp() / "declared-owned-temp"
    base.mkdir(mode=0o700)
    return base


@pytest.fixture(autouse=True)
def _declare_owned_temp_scope(monkeypatch, _owned_scope_base):
    """Give tests a declared root and ledger, and quarantine scope removals.

    Only the deletion hook local to ``temp_scope`` is replaced, by a rename into
    a directory outside the declared root; ``os.unlink`` and ``os.rmdir`` are
    left as they are for every other test.
    """
    test_dir = _owned_scope_base / uuid.uuid4().hex
    test_dir.mkdir(mode=0o700)
    root = test_dir / "root"
    root.mkdir(mode=0o700)
    ledger = test_dir / "ledger.jsonl"
    monkeypatch.setenv("RP_TEMP_ROOT", str(root))
    monkeypatch.setenv("RP_TEMP_LEDGER", str(ledger))

    moved_to = test_dir / "quarantine"
    moved_to.mkdir(mode=0o700)

    def quarantine(name, dir_fd, is_dir):
        target = os.open(moved_to, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.rename(name, f"quarantined-{uuid.uuid4().hex}", src_dir_fd=dir_fd, dst_dir_fd=target)
        finally:
            os.close(target)

    monkeypatch.setattr("temp_scope._remove_entry", quarantine)
