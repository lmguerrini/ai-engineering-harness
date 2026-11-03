"""Contract tests for path-free storage arithmetic."""

import ast
from collections.abc import Mapping
from pathlib import Path

import pytest

import storage_contract as contract
from errors import IntegrityError


def row(resource_class="NORMAL", estimate=10, state="planned"):
    return {
        "resource_class": resource_class,
        "est_disk_bytes": estimate,
        "execution_state": state,
    }


def project(*args, **kwargs):
    kwargs.setdefault("unknown_estimate_bytes", 80)
    kwargs.setdefault("light_allowance_bytes", 8)
    return contract.project_budget(*args, **kwargs)


def test_estimate_resolves_unknown_by_class_and_rejects_zero_fallback():
    kwargs = {"unknown_estimate_bytes": 80, "light_allowance_bytes": 8}
    assert contract.estimate_disk_bytes("LIGHT", "UNKNOWN", **kwargs) == 8
    assert contract.estimate_disk_bytes("NORMAL", "UNKNOWN", **kwargs) == 80
    assert contract.estimate_disk_bytes("HEAVY", "UNKNOWN", **kwargs) == 80
    assert contract.estimate_disk_bytes("LIGHT", 0, **kwargs) == 0
    with pytest.raises(IntegrityError, match="nonzero"):
        contract.estimate_disk_bytes(
            "LIGHT", "UNKNOWN", unknown_estimate_bytes=80, light_allowance_bytes=0
        )


@pytest.mark.parametrize("value", [True, False, -1, 1.0, None, 2**63])
def test_validate_bytes_rejects_non_integer_negative_and_oversized_values(value):
    with pytest.raises(IntegrityError) as caught:
        contract.validate_bytes(value)
    assert caught.value.cause


def test_estimate_refuses_unknown_classes_and_bad_fallbacks():
    with pytest.raises(IntegrityError, match="resource_class"):
        contract.estimate_disk_bytes(
            "OTHER", 2, unknown_estimate_bytes=8, light_allowance_bytes=1
        )
    with pytest.raises(IntegrityError, match="integer"):
        contract.estimate_disk_bytes(
            "NORMAL", "UNKNOWN", unknown_estimate_bytes=True, light_allowance_bytes=1
        )


def test_projection_counts_planned_running_and_excludes_done_rows():
    result = project(
        20,
        "EXACT",
        100,
        0.8,
        [row(estimate=10), row(estimate=7, state="running"), row(estimate=90, state="done")],
    )
    assert result["projected_bytes"] == 37
    assert result["projected_verdict"] == "OK"
    assert result["exact"] is True


def test_unknown_estimate_rows_use_class_standins_in_all_execution_states():
    result = project(
        20,
        "EXACT",
        1000,
        0.8,
        [
            row("NORMAL", "UNKNOWN", "planned"),
            row("LIGHT", "UNKNOWN", "running"),
            row("HEAVY", "UNKNOWN", "done"),
        ],
    )
    assert result["projected_bytes"] == 108


def test_unknown_usage_is_not_zero_and_lower_bound_never_claims_exact_ok():
    unknown = project("UNKNOWN", "UNKNOWN", 100, 0.8, [])
    assert unknown["verdict"] == "UNKNOWN"
    assert unknown["projected_bytes"] == "UNKNOWN"
    assert unknown["projected_over"] == "UNKNOWN"
    lower = project(1, "LOWER_BOUND", 100, 0.8, [])
    assert lower["verdict"] == "UNKNOWN"
    assert lower["exact"] is False
    assert lower["projected_verdict"] == "UNKNOWN"


@pytest.mark.parametrize(
    "used,expected_over",
    [(20, "UNKNOWN"), (100, "UNKNOWN"), (101, True)],
)
def test_lower_bound_projected_over_only_claims_proven_overage(used, expected_over):
    result = project(used, "LOWER_BOUND", 100, 0.8, [])
    assert result["projected_over"] == expected_over


@pytest.mark.parametrize(
    "quality,used,expected",
    [
        ("EXACT", 20, "OK"),
        ("EXACT", 80, "WARN"),
        ("EXACT", 100, "WARN"),
        ("EXACT", 101, "OVER"),
        ("UNKNOWN", 20, "UNKNOWN"),
    ],
)
def test_budget_verdicts(quality, used, expected):
    assert project(used, quality, 100, 0.8, [])["verdict"] == expected


def test_warn_threshold_uses_exact_decimal_fraction():
    assert project(7, "EXACT", 100, 0.07, [])["verdict"] == "WARN"


@pytest.mark.parametrize(
    "bad",
    [
        {"resource_class": "NORMAL", "est_disk_bytes": 1},
        {"resource_class": "NORMAL", "est_disk_bytes": 1,
         "execution_state": "planned", "extra": 2},
        row(resource_class="OTHER"),
        row(state="paused"),
        row(estimate=True),
        row(estimate=-2),
    ],
)
def test_estimate_rows_are_closed_and_validated(bad):
    with pytest.raises(IntegrityError) as caught:
        project(1, "EXACT", 100, 0.8, [bad])
    assert caught.value.cause


@pytest.mark.parametrize(
    "args",
    [
        (True, "EXACT", 100, 0.8),
        (1, "exact", 100, 0.8),
        (1, "EXACT", True, 0.8),
        (1, "EXACT", -1, 0.8),
        (1, "EXACT", 0, 0.8),
        (1, "EXACT", 100, 0),
        (1, "EXACT", 100, 1),
        (1, "EXACT", 100, float("nan")),
        (1, "EXACT", 100, float("inf")),
        (1, "EXACT", 100, 10**400),
        ("UNKNOWN", "EXACT", 100, 0.8),
        ("UNKNOWN", "LOWER_BOUND", 100, 0.8),
        (1, "EXACT", 2**63, 0.8),
    ],
)
def test_projection_refuses_invalid_quality_bytes_and_fraction(args):
    used, quality, budget, fraction = args
    with pytest.raises(IntegrityError) as caught:
        project(used, quality, budget, fraction, [])
    assert caught.value.cause


class ChangingMapping(Mapping):
    """A mapping that changes a value if a caller reads it more than once."""

    def __init__(self, values):
        self.values = values
        self.state_reads = 0

    def __getitem__(self, key):
        if key == "execution_state":
            self.state_reads += 1
            if self.state_reads > 1:
                return "invalid"
        return self.values[key]

    def __iter__(self):
        return iter(self.values)

    def __len__(self):
        return len(self.values)


def test_projection_validates_the_closed_row_snapshot():
    changing = ChangingMapping(row())
    result = project(1, "EXACT", 100, 0.8, [changing])
    assert result["projected_bytes"] == 11
    assert changing.state_reads == 1


def test_storage_module_imports_are_allowlisted_and_have_no_dynamic_import_or_open():
    path = Path(contract.__file__)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    allowed = {
        "__future__", "math", "fractions", "collections", "collections.abc",
        "typing", "re", "errors", "storage_contract", "evidence_index",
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
