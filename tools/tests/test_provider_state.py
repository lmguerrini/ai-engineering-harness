import ast
import json
from pathlib import Path

import pytest

import provider_state


IDENTITY = ("surface-x", "family-x", "client-x", "model-x", "high",
            "read-only", "none", "subscription")


def _inventory(path, state, *, observed_at=100.0, entries=True):
    path.write_text(json.dumps({
        "schema": provider_state.SCHEMA, "observed_at": observed_at,
        "source": "adapter-x", "entries": [
            {"identity": list(IDENTITY), "state": state, "reason": "observed"}
        ] if entries else [],
    }), encoding="utf-8")


def test_empty_and_missing_inventory_are_distinct_unknowns(tmp_path):
    path = tmp_path / "inventory.json"
    _inventory(path, provider_state.AVAILABLE, entries=False)
    assert provider_state.state_for(provider_state.read_inventory(path, now=100), IDENTITY) == "UNKNOWN"
    with pytest.raises(provider_state.MissingInventoryError, match="missing_inventory"):
        provider_state.read_inventory(tmp_path / "absent.json", now=100)


def test_unavailable_stale_and_malformed_are_named(tmp_path):
    path = tmp_path / "inventory.json"
    _inventory(path, provider_state.UNAVAILABLE)
    assert provider_state.state_for(provider_state.read_inventory(path, now=100), IDENTITY) == "UNAVAILABLE"
    stale = provider_state.read_inventory(path, now=500, max_age_s=30)[0]
    assert (stale.state, stale.reason) == ("UNKNOWN", "stale")
    path.write_text("{", encoding="utf-8")
    with pytest.raises(provider_state.InventoryError, match="malformed_inventory"):
        provider_state.read_inventory(path, now=100)


@pytest.mark.parametrize("first,last", [("AVAILABLE", "REFUSED"), ("REFUSED", "AVAILABLE")])
def test_later_inventory_read_wins_without_cache(tmp_path, first, last):
    path = tmp_path / "inventory.json"
    _inventory(path, first)
    assert provider_state.state_for(provider_state.read_inventory(path, now=100), IDENTITY) == first
    _inventory(path, last)
    assert provider_state.state_for(provider_state.read_inventory(path, now=100), IDENTITY) == last


def test_unqualified_is_derived_only_from_available_and_task_grade():
    assert provider_state.effective_state("AVAILABLE", "unprobed") == "UNQUALIFIED"
    assert provider_state.effective_state("AVAILABLE", "confirmed") == "AVAILABLE"
    assert provider_state.effective_state("AVAILABLE", "provisional") == "AVAILABLE"
    assert provider_state.effective_state("REFUSED", "unprobed") == "REFUSED"
    bounded = provider_state.RuntimeState(IDENTITY, "AVAILABLE", 100, "adapter-x", "x" * 1000)
    assert len(bounded.reason) <= 511 and bounded.reason.endswith("…")
    with pytest.raises(provider_state.InventoryError, match="invalid_runtime_state"):
        provider_state.RuntimeState(IDENTITY, "UNQUALIFIED", 100, "adapter-x", "observed")


def test_inventory_refuses_duplicate_future_derived_and_extra_fields(tmp_path):
    path = tmp_path / "inventory.json"
    _inventory(path, "AVAILABLE")
    document = json.loads(path.read_text(encoding="utf-8"))
    cases = [
        ({**document, "entries": document["entries"] * 2}, "duplicate_identity"),
        ({**document, "observed_at": 101}, "future_observation"),
        ({**document, "entries": [{**document["entries"][0], "state": "UNQUALIFIED"}]}, "invalid_entry"),
        ({**document, "unexpected": True}, "invalid_inventory_fields"),
        ({**document, "entries": [{**document["entries"][0], "unexpected": True}]}, "invalid_entry"),
    ]
    for case, code in cases:
        path.write_text(json.dumps(case), encoding="utf-8")
        with pytest.raises(provider_state.InventoryError, match=code):
            provider_state.read_inventory(path, now=100)


def test_deeply_nested_json_is_malformed_inventory(tmp_path):
    path = tmp_path / "inventory.json"
    path.write_text("[" * 100000 + "0" + "]" * 100000, encoding="utf-8")
    with pytest.raises(provider_state.InventoryError, match="malformed_inventory"):
        provider_state.read_inventory(path, now=100)


def _assert_reader_structure(source):
    tree = ast.parse(source)
    docstrings = {provider_state.__doc__, provider_state.read_inventory.__doc__,
                  provider_state.state_for.__doc__}
    allowed = {
        "", "NOT_INSTALLED", "UNAVAILABLE", "UNQUALIFIED", "QUOTA_EXHAUSTED",
        "REFUSED", "AVAILABLE", "UNKNOWN", "runtime-pack-provider-state-1",
        "PROVIDER_STATE_REFUSAL", "MISSING_INVENTORY", "invalid_runtime_state",
        "invalid_now", "invalid_max_age", "missing_inventory", "unreadable_inventory",
        "malformed_inventory", "invalid_schema", "invalid_inventory_fields",
        "future_observation", "invalid_entry", "duplicate_identity", "stale",
        "schema", "observed_at", "source", "entries", "identity", "state", "reason",
        "grade", "confirmed", "provisional", "utf-8", "…", "�",
    } | docstrings
    assert all(node.value in allowed for node in ast.walk(tree)
               if isinstance(node, ast.Constant) and isinstance(node.value, str))
    forbidden = {"socket", "subprocess", "urllib", "http", "importlib", "shutil"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name.split(".")[0] not in forbidden for alias in node.names)
        if isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden
            if node.module == "os":
                assert all(alias.name != "system" for alias in node.names)
        if isinstance(node, ast.Call):
            assert not (isinstance(node.func, ast.Name) and node.func.id == "__import__")
            assert not (isinstance(node.func, ast.Attribute) and
                        isinstance(node.func.value, ast.Name) and
                        (node.func.value.id in forbidden or
                         (node.func.value.id == "os" and node.func.attr == "system")))


def test_reader_has_no_process_network_or_model_allowlist_imports(tmp_path):
    source = Path(provider_state.__file__).read_text(encoding="utf-8")
    _assert_reader_structure(source)
    scratch = tmp_path / "provider_state.py"
    scratch.write_text(source + '\nMODEL_NAMES = ("surprise-model",)\n', encoding="utf-8")
    with pytest.raises(AssertionError):
        _assert_reader_structure(scratch.read_text(encoding="utf-8"))
    scratch.write_text(source + '\nimport importlib\nimportlib.import_module("subprocess")\n',
                       encoding="utf-8")
    with pytest.raises(AssertionError):
        _assert_reader_structure(scratch.read_text(encoding="utf-8"))
