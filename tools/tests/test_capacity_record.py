"""The only writer of CAPACITY.json, and the reader that quarantines (D36).

Round trip: what `write` puts on disk is what `check` reads back, with nothing
lost. Quarantine: a malformed entry is a sentence and a count while the rest
still load, and a writer asked to keep what it could not read refuses rather
than drops it. The reserve: a quota refresh (`--keep-existing`) keeps the
declared reserve field for field — an omitted `--reserve` is silence, not a
decision to clear — while an explicit `--reserve` replaces and the public
`write(..., reserve=None)` still clears. Read-only: `check`, `--help` and a
`--dry-run` leave every byte of a project untouched — asserted by hashing the
tree, not by reading source.
"""

import hashlib
import json
import os
import pathlib
import subprocess
import sys
import threading

import pytest

import capacity
import capacity_record
import resource_observation
import temp_scope
from temp_scope import OwnedTempScope
from errors import IntegrityError

#: The tool as a subprocess sees it, derived from the module rather than from
#: any machine's layout.
ROOT = pathlib.Path(capacity_record.__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "capacity_record.py"

#: A fixed moment, so a verdict here is about the reading and never about when
#: the suite happened to run.
_NOW = 1789000000.0


def test_failed_write_closes_scope_when_event_append_refuses(tmp_path, monkeypatch):
    scopes = []

    def fail_event(self, event, **data):
        scopes.append(self)
        raise OSError("injected ledger append failure")

    def fail_replace(*args):
        raise OSError("injected replace failure")

    monkeypatch.setattr(OwnedTempScope, "record_event", fail_event)
    monkeypatch.setattr(capacity_record.os, "replace", fail_replace)
    pool = capacity.Pool(pool_id="p", remaining=10, unit="requests",
                         observed_at="2026-09-03T04:00:00Z")
    with pytest.raises(IntegrityError, match="capacity record could not be written") as raised:
        capacity_record.write(tmp_path / "CAPACITY.json", pools=[pool], reserve=None,
                              written_by="test", now=_NOW)
    assert "injected ledger append failure" in " ".join(getattr(raised.value, "__notes__", []))
    assert isinstance(raised.value.__cause__, OSError)
    assert "injected replace failure" in str(raised.value.__cause__)
    assert len(scopes) == 1 and scopes[0].closed
    assert len(list(scopes[0].path.glob("*.tmp"))) == 1
    ledger = pathlib.Path(os.environ["RP_TEMP_LEDGER"])
    events = [json.loads(line) for line in ledger.read_text().splitlines()]
    assert any(row["event"] == "kept" and row.get("run_id") == scopes[0].run_id
               for row in events)


def test_failed_write_names_kept_file_when_both_ledger_appends_fail(tmp_path, monkeypatch):
    scopes = []
    original_append = temp_scope._append

    def fail_event(self, event, **data):
        scopes.append(self)
        raise OSError("event append failed")

    def fail_kept(path, record):
        if record["event"] == "kept":
            raise OSError("close append failed")
        return original_append(path, record)

    monkeypatch.setattr(OwnedTempScope, "record_event", fail_event)
    monkeypatch.setattr(temp_scope, "_append", fail_kept)
    monkeypatch.setattr(capacity_record.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("write failed")))
    pool = capacity.Pool(pool_id="p", remaining=10, unit="requests",
                         observed_at="2026-09-03T04:00:00Z")
    with pytest.raises(IntegrityError) as raised:
        capacity_record.write(tmp_path / "CAPACITY.json", pools=[pool], reserve=None,
                              written_by="test", now=_NOW)
    kept = list(scopes[0].path.glob("*.tmp"))
    assert len(kept) == 1 and kept[0].is_file() and scopes[0].closed
    assert isinstance(raised.value.__cause__, OSError) and "write failed" in str(raised.value.__cause__)
    notes = " ".join(raised.value.__notes__)
    assert str(kept[0]) in notes and "event append failed" in notes and "close append failed" in notes


def _quota_document(observed_at=_NOW - 60, windows=None):
    """A `runtime-pack-quota-1` document an adapter's observer might emit."""
    return {
        "schema": "runtime-pack-quota-1",
        "provider_id": "provider-a",
        "billing_pool_id": "pool-a",
        "observed_at": observed_at,
        "windows": windows if windows is not None else [
            {"name": "rolling_5h", "used_percentage": 62.5, "remaining_percentage": 37.5,
             "resets_at": observed_at + 3600},
        ],
    }


def _run(*argv):
    return subprocess.run([sys.executable, str(TOOL), *argv],
                          capture_output=True, text=True, timeout=120)


def _tree_digest(root):
    """Every file under a directory, by path and content."""
    digest = hashlib.sha256()
    for path in sorted(p for p in pathlib.Path(root).rglob("*") if p.is_file()):
        digest.update(str(path.relative_to(root)).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _write_pool(record, pool_id="pool-a", *, keep_existing=False, extra=()):
    """One CLI write of one pool from the standard quota document."""
    quota = pathlib.Path(str(record) + f".{pool_id}.quota.json")
    quota.write_text(json.dumps(_quota_document()), encoding="utf-8")
    argv = ["write", str(record), "--written-by", "the coordinator",
            "--pool-from", str(quota), "--pool-id", pool_id, "--kind", "independent",
            "--window", "rolling", "--window-name", "rolling_5h", "--now", str(_NOW)]
    if keep_existing:
        argv.append("--keep-existing")
    return _run(*argv, *extra), quota


def _two_pool_record(tmp_path):
    """A written record holding one observed pool and one 2.5.0-shaped pool."""
    record = tmp_path / "CAPACITY.json"
    observed = capacity.pool_from_observation(
        resource_observation.from_provider_quota(_quota_document()),
        pool_id="pool-a", kind="independent", window="rolling", window_name="rolling_5h")
    plain = capacity.Pool(pool_id="pool-b", remaining=340, unit="requests",
                          observed_at="2026-09-03T04:00:00Z")
    capacity_record.write(record, pools=[observed, plain], reserve=None,
                          written_by="the coordinator", now=_NOW)
    return record


# --- the round trip ----------------------------------------------------------------


def test_write_then_check_roundtrips_a_record(tmp_path):
    record = tmp_path / "CAPACITY.json"
    pool = capacity.pool_from_observation(
        resource_observation.from_provider_quota(_quota_document()),
        pool_id="pool-a", kind="independent", window="rolling", window_name="rolling_5h",
        billing_mode="subscription")
    document = capacity_record.write(
        record, pools=[pool], reserve=capacity.Reserve(coordinator=10),
        written_by="the coordinator at a capability boundary", now=_NOW)

    assert document["schema"] == capacity_record.SCHEMA
    assert document["written_at"] == "2026-09-10T00:26:40Z"
    assert document["written_by"] == "the coordinator at a capability boundary"
    assert json.loads(record.read_text(encoding="utf-8")) == document

    report = capacity_record.check(record, now=_NOW)
    assert report.schema_ok and report.pools_ok == 1 and not report.quarantined
    assert report.freshness == {"pool-a": "FRESH"}
    assert report.reserve == "declared"
    pools, quarantined = capacity_record.read_pools(record, now=_NOW)
    assert quarantined == [] and pools == [pool]


def _manifest_for_writer(mode="subscription"):
    return {
        "schema": "runtime-pack-provider-1", "provider_id": "provider-a", "vendor": "vendor-a",
        "gateway": "gateway-a.example",
        "surfaces": [{"surface": "cli-a", "client": "worker-a@gateway-a.example",
                      "protocol": "anthropic-compatible"}],
        "adapter": "anthropic-compatible-worker",
        "credential": {"kind": "subscription_key", "env_file_ref": "VENDOR_A_KEY_FILE",
                       "generic_env_forbidden": ["VENDOR_A_API_KEY"]},
        "billing": {"billing_mode": mode, "billing_pool_id": "pool-a", "windows": ["rolling_5h"],
                    "authorised_by": "decision-a-1", "overage_enabled": False,
                    "auto_topup_enabled": False, "metered_fallback_enabled": False},
        "capacity_observer": {"source": "human-reading", "freshness_horizon_s": 3600, "command": None},
        "discovery": None, "private_terms": [],
    }


@pytest.mark.parametrize("override,reason", [
    (("--billing-mode", "local"), "billing_mode mismatch"),
    (("--provider-id", "other-provider"), "provider_id mismatch"),
    (("--pool-id", "other-pool"), "billing_pool_id mismatch"),
])
def test_manifest_writer_mismatch_is_atomic_and_agreement_writes(tmp_path, override, reason):
    record = tmp_path / "CAPACITY.json"
    original = b'{"existing": "keep byte for byte"}\n'
    record.write_bytes(original)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(_manifest_for_writer()), encoding="utf-8")
    refused, _quota = _write_pool(record, extra=[*override, "--manifest", str(manifest)])
    assert refused.returncode != 0 and reason in refused.stdout + refused.stderr
    assert record.read_bytes() == original
    agreed, _quota = _write_pool(record, extra=["--billing-mode", "subscription", "--manifest", str(manifest)])
    assert agreed.returncode == 0, agreed.stderr
    assert hashlib.sha256(manifest.read_bytes()).hexdigest() in agreed.stdout
    assert json.loads(record.read_text(encoding="utf-8"))["pools"][0]["billing_mode"] == "subscription"


def test_manifest_writer_asks_the_shared_billing_comparison(tmp_path, monkeypatch):
    """The writer holds no comparison of its own: whatever `capacity.billing_mismatch`
    reports is what it refuses, and nothing is written."""
    record = tmp_path / "CAPACITY.json"
    original = b'{"existing": "keep byte for byte"}\n'
    record.write_bytes(original)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(_manifest_for_writer()), encoding="utf-8")
    quota = tmp_path / "quota.json"
    quota.write_text(json.dumps(_quota_document()), encoding="utf-8")
    asked = []

    def sentinel(pool=None, **kwargs):
        asked.append((pool, kwargs))
        return capacity.BillingMismatch("billing_mode", "sentinel-a", "capacity pool",
                                        "sentinel-b", "manifest")

    monkeypatch.setattr(capacity, "billing_mismatch", sentinel)
    with pytest.raises(IntegrityError, match="billing_mode mismatch: capacity pool states 'sentinel-a'"):
        capacity_record._cli(["write", str(record), "--written-by", "the coordinator",
                              "--pool-from", str(quota), "--pool-id", "pool-a", "--kind", "independent",
                              "--window", "rolling", "--window-name", "rolling_5h",
                              "--now", str(_NOW), "--manifest", str(manifest)])
    assert len(asked) == 1 and asked[0][0].pool_id == "pool-a"
    assert record.read_bytes() == original


def test_manifest_writer_rejects_duplicate_keys(tmp_path):
    record = tmp_path / "CAPACITY.json"
    original = b'{"existing": "keep byte for byte"}\n'
    record.write_bytes(original)
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"schema":"runtime-pack-provider-1","schema":"runtime-pack-provider-1"}',
                        encoding="utf-8")
    refused, _quota = _write_pool(record, extra=["--manifest", str(manifest)])
    assert refused.returncode != 0
    assert "repeats a key" in refused.stdout + refused.stderr
    assert record.read_bytes() == original


def test_keep_existing_roundtrips_the_other_pools(tmp_path):
    record = tmp_path / "CAPACITY.json"
    result, _quota = _write_pool(record, extra=["--reserve", "coordinator=10"])
    assert result.returncode == 0, result.stdout + result.stderr

    # A second pool from a document exposing a different window, keeping the
    # first: one pool per invocation is the rule, not the whole record at once.
    other = tmp_path / "quota-b.json"
    other.write_text(json.dumps(_quota_document(windows=[
        {"name": "monthly", "used_percentage": 10.0, "remaining_percentage": 90.0}])),
        encoding="utf-8")
    result = _run("write", str(record), "--written-by", "the coordinator",
                  "--pool-from", str(other), "--pool-id", "pool-b", "--kind", "independent",
                  "--window", "rolling", "--window-name", "monthly",
                  "--keep-existing", "--now", str(_NOW))
    assert result.returncode == 0, result.stdout + result.stderr
    pools, quarantined = capacity_record.read_pools(record, now=_NOW)
    assert quarantined == []
    assert sorted(p.pool_id for p in pools) == ["pool-a", "pool-b"]

    # The same pool_id again is a newer reading of THAT pool, not a duplicate.
    result, _quota = _write_pool(record, keep_existing=True)
    assert result.returncode == 0, result.stdout + result.stderr
    pools, quarantined = capacity_record.read_pools(record, now=_NOW)
    assert quarantined == []
    assert sorted(p.pool_id for p in pools) == ["pool-a", "pool-b"]

    # Without --keep-existing the record holds exactly the one pool written.
    lone = tmp_path / "lone.json"
    result, _quota = _write_pool(lone)
    assert result.returncode == 0, result.stdout + result.stderr
    pools, _ = capacity_record.read_pools(lone, now=_NOW)
    assert [p.pool_id for p in pools] == ["pool-a"]


def test_a_quota_document_roundtrips_onto_a_pool_with_its_provenance(tmp_path):
    record = tmp_path / "CAPACITY.json"
    result, _quota = _write_pool(record, extra=["--billing-mode", "subscription"])
    assert result.returncode == 0, result.stdout + result.stderr

    pools, quarantined = capacity_record.read_pools(record, now=_NOW)
    assert quarantined == []
    assert pools[0].observation["provenance"] == "provider_endpoint"
    assert pools[0].billing_mode == "subscription"
    # `--provider-id` absent: the reading's own attribution, not UNKNOWN beside
    # a figure that names its provider.
    assert pools[0].provider_id == "provider-a"


def test_a_duplicate_pool_id_refuses_the_roundtrip(tmp_path):
    """Two entries with one id are two readings racing to be the one a
    coordinator believes; the writer refuses before it opens anything."""
    record = tmp_path / "CAPACITY.json"
    pool = capacity.Pool(pool_id="pool-a", remaining=10, observed_at="2026-09-03T04:00:00Z")
    with pytest.raises(IntegrityError) as caught:
        capacity_record.write(record, pools=[pool, pool], reserve=None,
                              written_by="the coordinator", now=_NOW)
    assert "each pool once" in caught.value.render()
    with pytest.raises(IntegrityError):
        capacity_record.write(record, pools=[{"pool_id": "pool-a"}], reserve=None,
                              written_by="the coordinator", now=_NOW)
    assert not record.exists()


@pytest.mark.parametrize("document", [
    '{"pools":[],"pools":[]}',
    '{"pools":[{"pool_id":"p","remaining":1,"remaining":2}]}',
    '{"/Users/someone/private":1,"/Users/someone/private":2}',
])
def test_record_reader_refuses_repeated_json_keys(tmp_path, document):
    record = tmp_path / "CAPACITY.json"
    record.write_text(document, encoding="utf-8")
    with pytest.raises(IntegrityError, match="repeats a JSON key") as caught:
        capacity_record.check(record, now=_NOW)
    assert len(caught.value.render()) < 400
    assert "/Users/" not in caught.value.render()
    with pytest.raises(IntegrityError, match="repeats a JSON key"):
        capacity_record.read_pools(record, now=_NOW)
    checked = _run("check", str(record), "--now", str(_NOW))
    assert checked.returncode != 0
    assert "repeats a JSON key" in checked.stdout + checked.stderr


@pytest.mark.parametrize("second_remaining", [20, -1])
def test_record_reader_quarantines_every_duplicate_pool_id(tmp_path, second_remaining):
    record = tmp_path / "CAPACITY.json"
    observed_at = capacity_record._iso_utc(_NOW)
    record.write_text(json.dumps({"pools": [
        {"pool_id": "p", "remaining": 10, "observed_at": observed_at},
        {"pool_id": "p", "remaining": second_remaining, "observed_at": observed_at},
        {"pool_id": "other", "remaining": 5, "observed_at": observed_at},
    ]}), encoding="utf-8")
    report = capacity_record.check(record, now=_NOW)
    assert report.pools_ok == 1 and len(report.quarantined) == 2
    assert report.freshness == {"other": "FRESH"}
    assert all("duplicate pool_id" in sentence for sentence in report.quarantined)
    pools, quarantined = capacity_record.read_pools(record, now=_NOW)
    assert [pool.pool_id for pool in pools] == ["other"]
    assert len(quarantined) == 2
    checked = _run("check", str(record), "--now", str(_NOW))
    assert checked.returncode == 1
    assert "2 quarantined" in checked.stdout


def test_a_blank_written_by_refuses_the_roundtrip(tmp_path):
    record = tmp_path / "CAPACITY.json"
    quota = tmp_path / "quota.json"
    quota.write_text(json.dumps(_quota_document()), encoding="utf-8")
    # A blank attribution is nobody, and a record nobody stands behind is the
    # shape this module exists to replace.
    blank = _run("write", str(record), "--written-by", "   ",
                 "--pool-from", str(quota), "--pool-id", "pool-a", "--kind", "independent",
                 "--window", "rolling", "--window-name", "rolling_5h", "--now", str(_NOW))
    assert blank.returncode == 2
    assert "blank attribution" in blank.stdout + blank.stderr
    assert not record.exists()


# --- quarantine: a sentence and a count, never a silent drop ------------------------


def test_a_hand_edited_entry_is_quarantined_while_the_rest_still_read(tmp_path):
    record = _two_pool_record(tmp_path)
    document = json.loads(record.read_text(encoding="utf-8"))
    document["pools"][0]["a_key_nobody_declared"] = True
    record.write_text(json.dumps(document, indent=2), encoding="utf-8")

    report = capacity_record.check(record, now=_NOW)
    assert report.pools_ok == 1 and len(report.quarantined) == 1
    sentence = report.quarantined[0]
    assert "pool entry 1" in sentence and "pool-a" in sentence
    assert "a_key_nobody_declared" in sentence
    # The untouched 2.5.0-shaped entry still reads — and is judged by this
    # module's own ceiling, a week-old reading with no observation of its own.
    assert report.freshness == {"pool-b": "STALE"}

    result = _run("check", str(record), "--now", str(_NOW))
    assert result.returncode == 1
    assert "1 quarantined" in result.stdout and sentence in result.stdout
    assert "Traceback" not in result.stderr


def test_a_malformed_unit_entry_is_quarantined_while_its_sibling_still_reads(tmp_path):
    """This reader's per-entry quarantine could never fire on a
    malformed unit, because `capacity.Pool` accepted any value for one. The
    constructor refuses a non-text unit now, so the hand-edited entry becomes
    a sentence and a count while the observed pool beside it still loads."""
    record = _two_pool_record(tmp_path)
    document = json.loads(record.read_text(encoding="utf-8"))
    document["pools"][1]["unit"] = 7
    record.write_text(json.dumps(document, indent=2), encoding="utf-8")

    report = capacity_record.check(record, now=_NOW)
    assert report.pools_ok == 1 and len(report.quarantined) == 1
    sentence = report.quarantined[0]
    assert "pool entry 2" in sentence and "pool-b" in sentence
    assert "unit" in sentence and "text" in sentence
    assert report.freshness == {"pool-a": "FRESH"}

    result = _run("check", str(record), "--now", str(_NOW))
    assert result.returncode == 1
    assert "1 quarantined" in result.stdout and sentence in result.stdout
    assert "Traceback" not in result.stderr


def test_a_nonfinite_provider_id_is_quarantined_while_its_sibling_still_reads(tmp_path):
    record = _two_pool_record(tmp_path)
    document = json.loads(record.read_text(encoding="utf-8"))
    document["pools"][1]["provider_id"] = float("nan")
    record.write_text(json.dumps(document), encoding="utf-8")

    pools, quarantined = capacity_record.read_pools(record, now=_NOW)
    assert [pool.pool_id for pool in pools] == ["pool-a"]
    assert len(quarantined) == 1
    assert "pool entry 2" in quarantined[0] and "pool-b" in quarantined[0]
    assert "provider_id" in quarantined[0] and "could not be read" in quarantined[0]
    report = capacity_record.check(record, now=_NOW)
    assert report.pools_ok == 1 and report.quarantined == tuple(quarantined)


def test_a_writer_never_overwrites_a_quarantined_entry(tmp_path):
    """`--keep-existing` over a record holding an unreadable entry: refused,
    exit 2, and the file left byte-identical — because overwriting it would be
    deciding, silently, that the entry is gone."""
    record = _two_pool_record(tmp_path)
    document = json.loads(record.read_text(encoding="utf-8"))
    document["pools"][0]["a_key_nobody_declared"] = True
    record.write_text(json.dumps(document, indent=2), encoding="utf-8")
    quota = tmp_path / "quota.json"
    quota.write_text(json.dumps(_quota_document()), encoding="utf-8")
    before = record.read_bytes()

    result = _run("write", str(record), "--written-by", "the coordinator",
                  "--pool-from", str(quota), "--pool-id", "pool-b", "--kind", "independent",
                  "--window", "rolling", "--window-name", "rolling_5h",
                  "--keep-existing", "--now", str(_NOW))
    assert result.returncode == 2
    assert "never silently drops" in result.stdout + result.stderr
    assert record.read_bytes() == before


def test_a_document_without_a_pools_list_quarantines_rather_than_tracebacks(tmp_path):
    for shape in ({"pools": 1}, {"pools": {"pool_id": "x"}}, {}):
        record = tmp_path / "CAPACITY.json"
        record.write_text(json.dumps(shape), encoding="utf-8")
        result = _run("check", str(record), "--now", str(_NOW))
        assert result.returncode == 1, shape
        assert "carries no pools list" in result.stdout
        assert "Traceback" not in result.stderr
        pools, quarantined = capacity_record.read_pools(record, now=_NOW)
        assert pools == [] and len(quarantined) == 1


def test_a_record_with_no_schema_checks_as_a_250_document_without_quarantine(tmp_path):
    record = tmp_path / "CAPACITY.json"
    record.write_text(json.dumps({
        "pools": [{"pool_id": "shared", "kind": "shared_with_coordinator", "window": "rolling",
                   "remaining": "UNKNOWN", "active_workers": 1,
                   "observed_at": "2026-09-03T04:00Z"}],
        "reserve": {"coordinator": 10}}), encoding="utf-8")
    result = _run("check", str(record), "--now", str(_NOW))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "no schema declared; read as a 2.5.0 document" in result.stdout

    report = capacity_record.check(record, now=_NOW)
    assert report.schema_ok and report.pools_ok == 1 and not report.quarantined
    assert report.freshness == {"shared": "UNKNOWN"}


def test_an_observation_past_its_horizon_checks_as_stale(tmp_path):
    """Freshness is computed at READ time: the same record asked inside the
    reading's horizon is FRESH and asked later is STALE, with nothing stored
    that could pre-decide which."""
    record = tmp_path / "CAPACITY.json"
    quota = tmp_path / "quota.json"
    quota.write_text(json.dumps(_quota_document(observed_at=_NOW - 3600)), encoding="utf-8")
    assert _run("write", str(record), "--written-by", "the coordinator",
                "--pool-from", str(quota), "--pool-id", "pool-a", "--kind", "independent",
                "--window", "rolling", "--window-name", "rolling_5h",
                "--now", str(_NOW)).returncode == 0

    report = capacity_record.check(record, now=_NOW)
    assert report.freshness == {"pool-a": "STALE"}
    assert "pool-a: STALE" in capacity_record.render(report)
    earlier = capacity_record.check(record, now=_NOW - 3500)
    assert earlier.freshness == {"pool-a": "FRESH"}


def test_the_template_checks_clean_and_reads_stale_by_construction():
    """The shipped example carries placeholder timestamps in 2000, so it can
    never look fresh to a reader — an example that read FRESH would be a
    reading nobody made."""
    report = capacity_record.check(ROOT / "templates" / "CAPACITY.json.template", now=_NOW)
    assert report.schema_ok and report.pools_ok == 1 and not report.quarantined
    assert report.freshness == {"pool-a": "STALE"}


# --- the reserve a quota refresh keeps ----------------------------
#
# `--keep-existing` refreshes POOLS; it is not a decision about the reserve. An
# omitted `--reserve` used to reach `write(reserve=None)` and clear a declared
# reserve silently — omission is indistinguishable from decision only if the
# writer never looks, and this one now looks. Each test below carries its own
# finite control: the same command with the one flag changed that discriminates.


def test_a_quota_refresh_keeps_the_declared_reserve_field_for_field(tmp_path):
    """`--keep-existing` with no `--reserve` keeps all three fields exactly as
    declared; the dry run shows those bytes before any land."""
    record = tmp_path / "CAPACITY.json"
    declared = {"coordinator": 10.0, "result_consumption": 5.0, "repair_and_audit": 2.0}
    result, _quota = _write_pool(
        record, extra=["--reserve", "coordinator=10,result_consumption=5,repair_and_audit=2"])
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(record.read_text(encoding="utf-8"))["reserve"] == declared

    # The dry run exists to show exactly the bytes that would land: the kept
    # reserve, not a null.
    dry, _quota = _write_pool(record, keep_existing=True, extra=["--dry-run"])
    assert dry.returncode == 0, dry.stdout + dry.stderr
    assert json.loads(dry.stdout)["reserve"] == declared
    assert json.loads(record.read_text(encoding="utf-8"))["reserve"] == declared

    # The real refresh: `--reserve` appears nowhere on the command line.
    result, _quota = _write_pool(record, keep_existing=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(record.read_text(encoding="utf-8"))["reserve"] == declared
    assert capacity_record.check(record, now=_NOW).reserve == "declared"


def test_a_kept_reserve_keeps_unknown_as_unknown(tmp_path):
    """UNKNOWN is a first-class reading here, so a refresh keeps it rather than
    zeroing it into a number the project never declared."""
    record = tmp_path / "CAPACITY.json"
    result, _quota = _write_pool(record, extra=["--reserve", "coordinator=10"])
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(record.read_text(encoding="utf-8"))["reserve"] == {
        "coordinator": 10.0, "result_consumption": "UNKNOWN", "repair_and_audit": "UNKNOWN"}

    result, _quota = _write_pool(record, keep_existing=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(record.read_text(encoding="utf-8"))["reserve"] == {
        "coordinator": 10.0, "result_consumption": "UNKNOWN", "repair_and_audit": "UNKNOWN"}


def test_an_explicit_reserve_replaces_the_kept_one(tmp_path):
    """`--reserve` on a refresh is a decision, and it wins over what the record
    held."""
    record = tmp_path / "CAPACITY.json"
    result, _quota = _write_pool(
        record, extra=["--reserve", "coordinator=10,result_consumption=5,repair_and_audit=2"])
    assert result.returncode == 0, result.stdout + result.stderr

    result, _quota = _write_pool(
        record, keep_existing=True,
        extra=["--reserve", "coordinator=4,result_consumption=1,repair_and_audit=1"])
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(record.read_text(encoding="utf-8"))["reserve"] == {
        "coordinator": 4.0, "result_consumption": 1.0, "repair_and_audit": 1.0}


@pytest.mark.parametrize("reserve", [
    pytest.param(7, id="not-an-object"),
    pytest.param([1, 2], id="a-list"),
    pytest.param({"coordinator": "soon"}, id="a-quantity-nobody-declared"),
    pytest.param({"coordinator": 10, "surplus": 1}, id="a-field-nobody-declared"),
])
def test_keep_existing_refuses_a_reserve_it_cannot_read_without_mutating(
        tmp_path, reserve):
    """Same rule as a quarantined pool: a writer never silently discards what it
    could not read. Refused, named, byte-identical — unless `--reserve` states
    a replacement, which is a decision and proceeds."""
    record = _two_pool_record(tmp_path)
    document = json.loads(record.read_text(encoding="utf-8"))
    document["reserve"] = reserve
    record.write_text(json.dumps(document, indent=2), encoding="utf-8")
    before = record.read_bytes()

    refused, _quota = _write_pool(record, keep_existing=True)
    assert refused.returncode == 2
    said = refused.stdout + refused.stderr
    assert "reserve" in said and "never silently discards" in said
    assert "Traceback" not in refused.stderr
    assert record.read_bytes() == before

    # The finite control: an explicit --reserve replaces even a malformed one,
    # because stating it is the decision the omission was not.
    replaced, _quota = _write_pool(record, keep_existing=True,
                                   extra=["--reserve", "coordinator=1"])
    assert replaced.returncode == 0, replaced.stdout + replaced.stderr
    assert json.loads(record.read_text(encoding="utf-8"))["reserve"] == {
        "coordinator": 1.0, "result_consumption": "UNKNOWN", "repair_and_audit": "UNKNOWN"}


def test_a_write_without_keep_existing_clears_and_none_is_invented(tmp_path):
    """The documented clearing semantics, both of them: a fresh write (no
    `--keep-existing`, or no target yet) carries no reserve unless it states
    one, the public `write(..., reserve=None)` still clears, and keeping a
    record that declares no reserve invents none."""
    record = tmp_path / "CAPACITY.json"
    result, _quota = _write_pool(record, extra=["--reserve", "coordinator=10"])
    assert result.returncode == 0, result.stdout + result.stderr

    # Without --keep-existing the file is replaced wholesale: fresh-write
    # behaviour, reserve null because this invocation stated none.
    result, _quota = _write_pool(record)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(record.read_text(encoding="utf-8"))["reserve"] is None

    # The public call keeps its explicitly-clearing contract.
    pool = capacity.Pool(pool_id="pool-b", remaining=340, unit="requests",
                         observed_at="2026-09-03T04:00:00Z")
    document = capacity_record.write(record, pools=[pool], reserve=None,
                                     written_by="the coordinator", now=_NOW)
    assert document["reserve"] is None
    assert json.loads(record.read_text(encoding="utf-8"))["reserve"] is None

    # Keeping a record with no reserve invents none.
    result, _quota = _write_pool(record, keep_existing=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(record.read_text(encoding="utf-8"))["reserve"] is None
    assert capacity_record.check(record, now=_NOW).reserve == "absent"

    # An absent target is the documented fresh write, --keep-existing or not.
    absent = tmp_path / "absent.json"
    result, _quota = _write_pool(absent, keep_existing=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(absent.read_text(encoding="utf-8"))["reserve"] is None


# --- read-only by construction, asserted by hash ------------------------------------


def test_check_help_and_dry_run_are_readonly(tmp_path):
    record = tmp_path / "CAPACITY.json"
    result, _quota = _write_pool(record)
    assert result.returncode == 0, result.stdout + result.stderr
    before = _tree_digest(tmp_path)

    assert _run("--help").returncode == 0
    assert _run("check", str(record), "--now", str(_NOW)).returncode == 0
    dry = _run("write", str(record), "--dry-run", "--written-by", "the coordinator",
               "--pool-from", str(_quota), "--pool-id", "pool-a",
               "--kind", "independent", "--window", "rolling", "--window-name", "rolling_5h",
               "--keep-existing", "--now", str(_NOW))
    assert dry.returncode == 0, dry.stdout + dry.stderr
    assert json.loads(dry.stdout)["schema"] == capacity_record.SCHEMA

    assert _tree_digest(tmp_path) == before
    # And no residue: the atomic writer's temporary files are gone.
    assert sorted(path.name for path in tmp_path.iterdir()) == \
        ["CAPACITY.json", "CAPACITY.json.pool-a.quota.json"]


# --- bounded acquisition (opt-in max_bytes) --------------------------------------------
#
# `read_pools` is the OWNING reader of the capacity record, so the byte bound
# is an argument TO it rather than a second parser beside it. `None` is the
# legacy call and reads the whole file exactly as before; a bound is validated
# before anything opens, enforced on the READ itself (a file that grows after a
# prior `stat` is still capped), and refuses a nonregular file WITHOUT
# BLOCKING — `open(2)` on a FIFO blocks in the open.


def test_read_pools_takes_an_opt_in_byte_bound_enforced_on_the_read(tmp_path):
    record = _two_pool_record(tmp_path)
    # The legacy call is unchanged: the whole file, no bound, same answer.
    pools, quarantined = capacity_record.read_pools(record, now=_NOW)
    assert len(pools) == 2 and quarantined == []
    # A bound that holds the file is invisible to the caller.
    pools, quarantined = capacity_record.read_pools(
        record, now=_NOW, max_bytes=record.stat().st_size)
    assert len(pools) == 2 and quarantined == []
    with pytest.raises(IntegrityError) as caught:
        capacity_record.read_pools(record, now=_NOW, max_bytes=16)
    assert "larger" in caught.value.render()
    assert "capacity record" in caught.value.render()


@pytest.mark.parametrize("bad", [True, False, 0, -1, 1.5, "100"])
def test_a_bad_byte_bound_is_a_named_refusal_before_anything_opens(tmp_path, bad):
    record = _two_pool_record(tmp_path)
    with pytest.raises(IntegrityError) as caught:
        capacity_record.read_pools(record, now=_NOW, max_bytes=bad)
    assert "max_bytes" in caught.value.render()
    assert "positive whole number" in caught.value.render()


def test_a_fifo_record_is_refused_without_blocking(tmp_path):
    fifo = tmp_path / "CAPACITY.json"
    try:
        os.mkfifo(fifo)
    except (OSError, AttributeError, NotImplementedError) as exc:
        pytest.skip(f"a FIFO cannot be created here ({exc})")
    box = {}

    def _read():
        try:
            box["value"] = capacity_record.read_pools(fifo, now=_NOW, max_bytes=1024)
        except BaseException as exc:
            box["error"] = exc

    thread = threading.Thread(target=_read, daemon=True)
    thread.start()
    thread.join(3.0)
    assert not thread.is_alive(), "read_pools(max_bytes=...) blocked on a FIFO"
    assert isinstance(box["error"], IntegrityError)
    assert "not a regular file" in box["error"].render()


# --- numbers no float holds, nesting no parser follows -------------------------


def test_an_observation_moment_no_float_holds_reads_unknown_and_hides_no_other_pool(tmp_path):
    """A 400-digit integer parses, is stored without conversion, and used to die
    as an `OverflowError` inside the freshness verdict: `check` exited 1 with a
    traceback and the good pool beside it was never reported (D36)."""
    record = _two_pool_record(tmp_path)
    document = json.loads(record.read_text(encoding="utf-8"))
    document["pools"][0]["observation"]["observed_at"] = int("1" + "0" * 400)
    record.write_text(json.dumps(document), encoding="utf-8")

    result = _run("check", str(record), "--now", str(_NOW))
    assert "Traceback" not in result.stderr, result.stderr[-400:]
    assert result.returncode == 0, result.stdout + result.stderr
    assert "pool-a: UNKNOWN" in result.stdout
    assert "pool-b: STALE" in result.stdout

    report = capacity_record.check(record, now=_NOW)
    assert report.freshness == {"pool-a": "UNKNOWN", "pool-b": "STALE"}


def test_a_record_nested_beyond_what_the_parser_follows_is_a_named_refusal(tmp_path):
    record = tmp_path / "CAPACITY.json"
    record.write_text("[" * 100000 + "]" * 100000, encoding="utf-8")

    with pytest.raises(IntegrityError) as caught:
        capacity_record.check(record, now=_NOW)
    assert "nested beyond what this reader will follow" in caught.value.render()

    result = _run("check", str(record), "--now", str(_NOW))
    assert result.returncode == 2, result.stdout + result.stderr
    assert "Traceback" not in result.stderr, result.stderr[-400:]
    assert "nested beyond what this reader will follow" in result.stdout + result.stderr


def test_a_window_name_is_written_only_for_a_pool_that_states_one(tmp_path):
    """A pool built without an observation serializes exactly the keys it
    always did, so a reader that predates the field still reads it; one built
    from an observation names the window it is measured against, and reading
    the record back loses nothing."""
    record = _two_pool_record(tmp_path)
    entries = {entry["pool_id"]: entry
               for entry in json.loads(record.read_text(encoding="utf-8"))["pools"]}
    assert entries["pool-a"]["window_name"] == "rolling_5h"
    assert "window_name" not in entries["pool-b"]
    pools, quarantined = capacity_record.read_pools(record, now=_NOW)
    assert not quarantined
    assert {pool.pool_id: pool.window_name for pool in pools} == {
        "pool-a": "rolling_5h", "pool-b": None}
