"""Contract tests for path-free artifact lifecycle records."""

import ast
from pathlib import Path
import subprocess
import sys

import pytest

import artifact_contract as contract
import evidence_index
from errors import IntegrityError

REFERENCE = "sha256-" + "a" * 64 + "-fixture-report"


def retention(**overrides):
    value = {
        "policy": "keep",
        "days": "UNKNOWN",
        "until": "UNKNOWN",
        "reason": "record",
    }
    value.update(overrides)
    return value


def document(**overrides):
    value = {
        "artifact_id": "artifact-17",
        "kind": "snapshot",
        "state": "ARCHIVE",
        "zone": "HISTORICAL",
        "protections": [],
        "retention": retention(),
        "evidence_refs": [REFERENCE],
        "source_refs": ["source-2"],
    }
    value.update(overrides)
    return value


def test_valid_contract_is_copied_into_the_closed_shape():
    source = document()
    result = contract.validate_artifact_contract(source)
    assert result == source
    assert result is not source
    assert result["protections"] is not source["protections"]
    assert result["retention"] is not source["retention"]
    assert result["evidence_refs"] is not source["evidence_refs"]


@pytest.mark.parametrize(
    "change",
    [
        {"extra": 1},
        {"artifact_id": None},
        {"kind": "unknown-kind"},
        {"state": "UNKNOWN_STATE"},
        {"zone": "LOCAL"},
        {"protections": ["UNKNOWN_PROTECTION"]},
        {"protections": "RECENT"},
        {"evidence_refs": "evidence-1"},
        {"source_refs": "source-1"},
    ],
)
def test_contract_rejects_invalid_fields_and_open_shapes(change):
    value = document()
    value.update(change)
    with pytest.raises(IntegrityError) as caught:
        contract.validate_artifact_contract(value)
    assert caught.value.cause


@pytest.mark.parametrize(
    "identifier",
    [
        chr(47) + "machine" + chr(47) + "item",
        "folder/item",
        "folder\\item",
        "~item",
        "C:\\item",
        "C:item",
        "C:",
        ".",
        "..",
        "a\x00b",
        "a\nb",
        " id ",
        "   ",
        "\t",
        "\u200b",
        "x" * 257,
    ],
)
def test_opaque_identifiers_refuse_paths_controls_padding_and_unbounded_values(identifier):
    with pytest.raises(IntegrityError) as caught:
        contract.validate_artifact_contract(document(artifact_id=identifier))
    assert caught.value.cause
    with pytest.raises(IntegrityError):
        contract.validate_artifact_contract(document(source_refs=[identifier]))


@pytest.mark.parametrize(
    "retention_value",
    [
        retention(policy="keep", days=1),
        retention(policy="days", days=True),
        retention(policy="days", days=-1),
        retention(policy="until-superseded", until="UNKNOWN"),
        retention(policy="UNKNOWN", days=1),
        {"policy": "keep", "days": "UNKNOWN", "until": "UNKNOWN"},
        retention(extra=1),
        retention(policy="until-superseded", until="folder/item"),
    ],
)
def test_retention_schema_and_conditional_fields_are_enforced(retention_value):
    with pytest.raises(IntegrityError) as caught:
        contract.validate_artifact_contract(document(retention=retention_value))
    assert caught.value.cause


@pytest.mark.parametrize(
    "value",
    [
        retention(policy="days", days=0),
        retention(policy="days", days=7),
        retention(policy="until-superseded", until="artifact-9"),
    ],
)
def test_valid_conditional_retention_cases(value):
    assert contract.validate_artifact_contract(document(retention=value))["retention"] == value


def test_missing_contract_and_retention_keys_are_refused():
    value = document()
    del value["kind"]
    with pytest.raises(IntegrityError, match="missing"):
        contract.validate_artifact_contract(value)
    value = document()
    del value["retention"]["reason"]
    with pytest.raises(IntegrityError, match="missing"):
        contract.validate_artifact_contract(value)


def test_retention_reason_is_free_text_record_data_not_a_path_identifier():
    reason = "see " + chr(47) + "reference/location if needed"
    result = contract.validate_artifact_contract(
        document(retention=retention(reason=reason))
    )
    assert result["retention"]["reason"] == reason


@pytest.mark.parametrize(
    "state,protections,expected",
    [
        ("ACTIVE", [], True),
        ("REQUIRED_EVIDENCE", [], True),
        ("UNKNOWN", [], True),
        ("ARCHIVE", [], False),
        ("ARCHIVE", ["RECENT"], True),
        ("REGENERABLE", [], False),
        ("ORPHANED", [], False),
    ],
)
def test_non_proposable_decisions(state, protections, expected):
    assert contract.is_non_proposable(state, protections) is expected


def test_non_proposable_accepts_any_non_string_sequence_of_protections():
    assert contract.is_non_proposable("ARCHIVE", ("RECENT",)) is True
    assert contract.is_non_proposable("ARCHIVE", ()) is False


@pytest.mark.parametrize(
    "state,protections",
    [("bogus", []), ("ARCHIVE", ["bogus"]), ("ARCHIVE", "RECENT")],
)
def test_non_proposable_refuses_invalid_arguments(state, protections):
    with pytest.raises(IntegrityError) as caught:
        contract.is_non_proposable(state, protections)
    assert caught.value.cause


@pytest.mark.parametrize(
    "bad_reference", ["sha256-deadbeef", "source-2", ".." + chr(47) + "evidence"]
)
def test_evidence_references_must_match_evidence_index_grammar(bad_reference):
    with pytest.raises(IntegrityError, match="evidence reference grammar"):
        contract.validate_artifact_contract(document(evidence_refs=[bad_reference]))


@pytest.mark.parametrize(
    "name",
    [
        "folder/item", "..", "folder\\item", "bad\x00name", "bad\tname",
        "zero\u200bwidth", "x" * 256,
    ],
)
def test_evidence_reference_names_are_single_bounded_filename_components(name):
    reference = "sha256-" + "a" * 64 + "-" + name
    with pytest.raises(IntegrityError):
        contract.validate_artifact_contract(document(evidence_refs=[reference]))


@pytest.mark.parametrize("name", ["x" * 200, "interior space"])
def test_evidence_reference_names_allow_long_and_spaced_components(name):
    reference = "sha256-" + "a" * 64 + "-" + name
    assert contract.validate_artifact_contract(
        document(evidence_refs=[reference])
    )["evidence_refs"] == [reference]


def test_artifact_reference_pattern_matches_evidence_index():
    assert contract._REFERENCE.pattern == evidence_index._REFERENCE.pattern


def test_contract_imports_do_not_load_path_or_glob_modules_in_isolation():
    tools_dir = str(Path(__file__).resolve().parent.parent)
    code = (
        "import sys; sys.path.insert(0, " + repr(tools_dir) + "); "
        "import artifact_contract, storage_contract; "
        "assert 'pathlib' not in sys.modules; assert 'glob' not in sys.modules"
    )
    subprocess.run(
        [sys.executable, "-I", "-B", "-c", code], check=True, capture_output=True, text=True
    )


def test_artifact_module_imports_are_allowlisted_and_have_no_dynamic_import_or_open():
    path = Path(contract.__file__)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    allowed = {
        "__future__", "math", "fractions", "collections", "collections.abc",
        "typing", "re", "errors", "storage_contract",
    }
    imported = set()
    relative = []
    dynamic_import = False
    calls_open = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                relative.append(node.lineno)
            elif node.module:
                imported.add(node.module)
        elif isinstance(node, ast.Call):
            dynamic_import |= isinstance(node.func, ast.Name) and node.func.id == "__import__"
            calls_open |= (
                isinstance(node.func, ast.Name) and node.func.id == "open"
            ) or (isinstance(node.func, ast.Attribute) and node.func.attr == "open")
    assert imported <= allowed
    assert not relative
    assert not dynamic_import
    assert not calls_open
