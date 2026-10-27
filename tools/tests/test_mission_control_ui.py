"""Mission Control UI — pytest driver for the Node adversarial oracles.

The behavioral controls (deferred-fetch mode races, partial populations, envelope
authority, active roles, observed Git ranges, no fabricated zeros) live in
``mission_control_ui_oracles.cjs`` and run against the ACTUAL browser modules with
injected fake fetch/EventSource/timer collaborators — no network, no browser. This
module drives them through the resolved Node executable and adds the
static delivery checks that belong to Python: the entry page loads exactly the frozen
``/mc/`` asset allowlist, inline script never appears (the mission CSP is
``script-src 'self'`` with no inline), and the annual heatmap is contained by a bounded
internal scroll rather than overflowing the page.

Browser-level behaviour (real EventSource, real dialog focus trapping, real layout)
is re-executed by the coordinator in Chromium/WebKit; nothing here fakes a PASS.
"""

from __future__ import annotations

import os
import subprocess
import pathlib
import re

import pytest

from node_runtime import node_executable

HERE = pathlib.Path(__file__).resolve().parent
TOOLS = HERE.parent
MC = TOOLS / "mission_control"
ORACLES = HERE / "mission_control_ui_oracles.cjs"


def test_node_oracles_pass_against_actual_modules() -> None:
    """Every independent adversarial control must hold on the real modules."""
    proc = subprocess.run(
        [node_executable(), ORACLES.as_posix()],
        capture_output=True,
        text=True,
        timeout=120,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, (
        "mission_control_ui_oracles.cjs failed "
        f"(exit {proc.returncode}):\n{out[-4000:]}"
    )
    assert "MISSION CONTROL ORACLES PASSED" in out
    match = re.search(r"checks: (\d+), failures: (\d+)", out)
    assert match, f"oracle summary line missing:\n{out[-2000:]}"
    checks, failures = (int(g) for g in match.groups())
    assert failures == 0
    assert checks >= 60, f"expected a substantial control suite, saw {checks} checks"


def test_real_decisions_render_blockers_without_duplicates_or_commas() -> None:
    """REAL blocker cards join cleanly and only disclose additional blocker text."""
    script = r"""
const path = require('path');
const root = process.argv[1];
for (const name of ['domain.js', 'components.js', 'pages.js']) require(path.join(root, name));
const P = globalThis.MCPages;
function render(details) {
  return P.decisions({
    mode: 'real', state: {}, prefs: {},
    snapshot: { projects: details.map((detail, i) => ({
      id: 'p' + i, name: 'Project ' + i, blockers: [{ kind: 'human', detail, blocks: [] }],
      state: 'BLOCKED_ON_HUMAN', freshness: 'FRESH', nextAction: 'Review',
    })) },
  });
}
const two = render(['First blocker sentence.', 'Second blocker sentence.']);
if (two.includes('</section>,<section') || two.includes('</section>,')) throw new Error('comma leaked between blocker cards');
if ((two.match(/<summary>Full declared blocker<\/summary>/g) || []).length !== 0) throw new Error('identical one-sentence blocker was disclosed twice');
const oneSentence = render(['Single blocker sentence.']);
if (oneSentence.includes('<summary>Full declared blocker</summary>')) throw new Error('identical blocker has duplicate disclosure');
const multi = render(['First sentence. Additional context follows.']);
if (!multi.includes('<summary>Full declared blocker</summary>') || !multi.includes('<p>First sentence. Additional context follows.</p>')) throw new Error('multi-sentence blocker disclosure missing');
"""
    proc = subprocess.run(
        [node_executable(), "-e", script, MC.as_posix()],
        capture_output=True,
        text=True,
        timeout=120,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, f"Decisions rendering regression failed:\n{out[-3000:]}"


def _run_oracle_fragment(mode: str) -> subprocess.CompletedProcess:
    """Run the oracle's own runner fragment in isolation.

    ``MC_ORACLE_SELF_TEST=late-rejection`` re-executes the observed counterexample
    (docs/ACCEPTANCE-RUNNER-COUNTEREXAMPLE.json) against the REAL verdict fragment with
    a single rejected-promise control and no product modules; ``clean`` runs one
    accounted control through the same fragment. The oracle itself also re-runs this
    pair as a control — these are the Python-side witnesses of the same boundary.
    """
    return subprocess.run(
        [node_executable(), ORACLES.as_posix()],
        capture_output=True,
        text=True,
        timeout=120,
        env=dict(os.environ, MC_ORACLE_SELF_TEST=mode),
    )


def test_late_unhandled_rejection_cannot_exit_zero_or_print_passed() -> None:
    """Counterexample regression: a late unhandled rejection fails closed, never exit 0.

    The observed red printed ``checks: 0, failures: 0`` + PASSED and exited 0 while the
    process unhandledRejection handler printed FAIL one event-loop turn too late. The
    verdict must now be computed only after real event-loop turns have accounted
    uncaught/rejected control work: nonzero exit, no PASSED, the rejection counted in
    exactly one summary.
    """
    proc = _run_oracle_fragment("late-rejection")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode != 0, (
        f"a late unhandled rejection exited {proc.returncode}:\n{out[-2000:]}"
    )
    assert "MISSION CONTROL ORACLES PASSED" not in (proc.stdout or ""), out[-2000:]
    assert "synthetic late rejection control" in (proc.stderr or ""), (
        "the rejection must be reported, not suppressed"
    )
    assert "MISSION CONTROL ORACLES FAILED" in (proc.stderr or ""), out[-2000:]
    summaries = re.findall(r"checks: (\d+), failures: (\d+)", proc.stdout or "")
    assert len(summaries) == 1, f"exactly one summary line expected:\n{out[-2000:]}"
    assert int(summaries[0][1]) >= 1, f"the rejection is not counted as a failure: {summaries[0][1]}"


def test_clean_fragment_run_prints_one_summary_and_one_passed() -> None:
    """The same fragment without a rejection still succeeds exactly once — not vacuous."""
    proc = _run_oracle_fragment("clean")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, f"clean fragment run failed:\n{out[-2000:]}"
    assert len(re.findall(r"checks: \d+, failures: \d+", proc.stdout or "")) == 1, out[-2000:]
    assert (proc.stdout or "").count("MISSION CONTROL ORACLES PASSED") == 1, out[-2000:]
    assert "FAIL" not in (proc.stderr or ""), out[-2000:]


def test_index_loads_exactly_the_frozen_allowlist() -> None:
    """index.html must load the fixed /mc/ modules the server allowlists — no more."""
    html = (MC / "index.html").read_text(encoding="utf-8")
    server = (TOOLS / "mission_control_server.py").read_text(encoding="utf-8")
    names = re.search(r"MC_ASSET_NAMES = \(([^)]*)\)", server)
    assert names, "server allowlist not found"
    allowlisted = set(re.findall(r'"([^"]+)"', names.group(1)))
    loaded = set(re.findall(r'<script src="/mc/([^"]+)"', html)) | set(
        re.findall(r'<link rel="stylesheet" href="/mc/([^"]+)"', html)
    )
    assert loaded, "index.html loads no /mc/ assets"
    assert loaded <= allowlisted, f"index.html loads non-allowlisted assets: {sorted(loaded - allowlisted)}"
    for required in ("tokens.css", "domain.js", "telemetry.js", "components.js", "pages.js", "app.js"):
        assert required in loaded, f"index.html must load {required}"
    # Root page only: no asset path may name the filesystem outside the fixed map.
    assert '"/mc/../' not in html and "/mc/.." not in html
    assert "<script>" not in html and not re.search(r"<script(?![^>]*src=)[^>]*>", html), (
        "the mission CSP forbids inline script; app code must live in /mc/app.js"
    )


def test_csp_connects_only_to_self() -> None:
    """REAL uses one fetch + one EventSource to the same origin; CSP must allow only self."""
    html = (MC / "index.html").read_text(encoding="utf-8")
    csp = re.search(r'Content-Security-Policy" content="([^"]+)"', html)
    assert csp, "index.html must carry its CSP"
    assert "connect-src 'self'" in csp.group(1)
    assert "default-src 'none'" in csp.group(1)


def test_heatmap_is_contained_by_bounded_internal_scroll() -> None:
    """53 week columns at >=11px cannot fit 390px: the grid must scroll INSIDE its panel."""
    css = (MC / "tokens.css").read_text(encoding="utf-8")
    scroll = re.search(r"\.heatmap-scroll\{[^}]*\}", css)
    assert scroll, "the heatmap container must be a bounded scroll region"
    rule = scroll.group(0)
    assert "overflow-x:auto" in rule, "heatmap overflow must scroll, not spill to the page"
    assert re.search(r"max-width:100%", rule)
    inner = re.search(r"\.heatmap-scroll \.heatmap-with-axis\{[^}]*\}", css)
    assert inner and re.search(r"min-width:\s*(6[0-9][0-9]|7[0-9][0-9])px", inner.group(0)), (
        "the 53-column grid needs a min-width so its >=11px cells survive inside the scroll"
    )
    assert css.count("min-width:11px") >= 1, "11px heat-cell floor must be preserved"


def test_timeline_and_secondary_copy_rules_are_view_local() -> None:
    """Activity title clamping, compact disclosures and secondary capability copy use
    local classes without changing global typography or spacing tokens."""
    css = (MC / "tokens.css").read_text(encoding="utf-8")
    title_rule = re.search(r"\.timeline-entry b\{[^}]*-webkit-line-clamp:2[^}]*\}", css)
    assert title_rule, "timeline titles must clamp to at most two lines"
    assert ".timeline-entry small{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}" in css
    assert ".timeline-method>summary" in css and ".about-readings>summary" in css
    assert ".capability-secondary" in css and ".decision-next" in css
    assert "--gap:" not in re.search(r"/\* Local secondary headings, compact disclosures and timeline\.[\s\S]*", css).group(0)


def test_transport_is_single_authority_in_source() -> None:
    """The telemetry adapter may name exactly one snapshot URL and one stream URL."""
    js = (MC / "telemetry.js").read_text(encoding="utf-8")
    assert len(re.findall(r"SNAPSHOT_URL\s*=\s*'", js)) == 1
    assert len(re.findall(r"EVENTS_URL\s*=\s*'", js)) == 1
    assert "new EventSourceImpl(EVENTS_URL)" in js
    assert js.count("new EventSourceImpl(") == 1, "only one EventSource construction site may exist"
    assert "generation" in js, "asynchronous continuations must be fenced by a generation"


@pytest.mark.parametrize(
    "module",
    ["domain.js", "telemetry.js", "components.js", "pages.js", "fixture.js", "app.js"],
)
def test_modules_parse(node_run, module: str) -> None:
    """Each shipped module must parse under Node."""
    proc = node_run(["--check", (MC / module).as_posix()])
    assert proc.returncode == 0, (module, proc.stderr[-2000:])


@pytest.fixture(scope="module")
def node_run():
    def run(args: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run(
            [node_executable(), *args], capture_output=True, text=True, timeout=120
        )

    return run
