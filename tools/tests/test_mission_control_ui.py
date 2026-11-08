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
TOKENS_CSS = MC / "tokens.css"
APP_JS = MC / "app.js"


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


def test_project_events_use_compact_exact_times_and_shrinkable_time_track() -> None:
    """Project activity keeps the exact source moment while fitting narrow grid panels."""
    script = r"""
const path = require('path');
const root = process.argv[1];
for (const name of ['domain.js', 'components.js', 'pages.js']) require(path.join(root, name));
const moment = '2026-10-22T09:47:31+02:00';
const project = {
  id: 'p1', name: 'Project', tier: 'active', state: 'READY', freshness: 'FRESH',
  capability: 'Build', events: [{ at: moment, text: 'A long event title that remains fully available and wraps in a narrow project panel', kind: 'decision' }],
  blockers: [], tasks: [], verification: [], resources: [], workers: null,
  mission: null, coordination: null, eta: null, progress: null,
  work: { active: null, blocked: null },
};
const html = globalThis.MCPages.project({
  mode: 'real', state: {}, prefs: { tz: 'Europe/Rome' }, project,
  snapshot: { projects: [project] },
});
const time = html.match(/<time\b[^>]*>[^<]*<\/time>/);
if (!time || !time[0].includes('datetime="' + moment + '"') || !time[0].includes('title="' + moment)) {
  throw new Error('project event time must preserve the exact source moment in datetime and title');
}
const display = time && time[0].match(/>([^<]*)<\/time>/);
if (!display || display[1].includes('09:47:31') || !/\d{2} [A-Z][a-z]{2} \d{2}:\d{2}/.test(display[1])) {
  throw new Error('project event display should be compact while retaining seconds in metadata');
}
if (!html.includes('A long event title that remains fully available and wraps in a narrow project panel')) {
  throw new Error('project event title was truncated or omitted');
}
"""
    proc = subprocess.run(
        [node_executable(), "-e", script, MC.as_posix()],
        capture_output=True,
        text=True,
        timeout=120,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, f"Project event rendering regression failed:\n{out[-3000:]}"
    css = (MC / "tokens.css").read_text(encoding="utf-8")
    rule = re.search(r"\.mini-event\{[^}]*\}", css)
    assert rule and "grid-template-columns:minmax(0,max-content)" in rule.group(0), (
        "the mini-event time track must be shrinkable"
    )
    assert ".mini-event b{overflow-wrap:anywhere}" in css, "long event titles must wrap"


def test_timeline_and_secondary_copy_rules_are_view_local() -> None:
    """Activity title clamping, compact disclosures and secondary capability copy use
    local classes without changing global typography or spacing tokens."""
    css = (MC / "tokens.css").read_text(encoding="utf-8")
    title_rule = re.search(r"\.timeline-entry b\{[^}]*-webkit-line-clamp:2[^}]*\}", css)
    assert title_rule, "timeline titles must clamp to at most two lines"
    assert ".timeline-entry small{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}" in css
    assert ".timeline-method>summary" in css and ".about-readings>summary" in css
    assert ".capability-secondary" in css and ".decision-next" in css
    local_selectors = (
        ".capability-secondary", ".directory-mission .capability-secondary",
        ".metric-summary .capability-secondary", ".about-readings,.timeline-method",
        ".decision-next", ".blocker-detail", ".activity-timeline",
        ".timeline-entry b", ".timeline-entry small",
    )
    for selector in local_selectors:
        rules = re.findall(r"(?:^|\})\s*" + re.escape(selector) + r"\{([^}]*)\}", css, re.MULTILINE)
        assert rules, f"missing local rule for {selector}"
        assert all("--gap:" not in rule for rule in rules), f"spacing token in {selector}"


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


def test_shared_responsive_constraints_and_project_window_arguments() -> None:
    css = (MC / "tokens.css").read_text()
    pages = (MC / "pages.js").read_text()
    assert ".ratio{grid-template-columns:minmax(0," in css
    assert "grid-template-columns:repeat(auto-fit,minmax(min(100%,12rem),1fr))" in css
    assert "@media(max-width:1100px){.ratio{grid-template-columns:minmax(0,1fr)}}" in css
    assert ".mode-control{flex:1 1 100%" in css
    assert "windows.map((w) => windowRow(w, ctx.prefs.tz, p.resources))" in pages
    assert "JSON.stringify(source[authKey])" not in pages


def _ring_parse_css(css: str) -> list[dict]:
    # Strip comments only outside quoted strings; CSS strings may contain comment markers.
    uncommented, i, quote = [], 0, None
    while i < len(css):
        ch = css[i]
        if quote:
            uncommented.append(ch)
            if ch == "\\":
                if i + 1 < len(css): uncommented.append(css[i + 1])
                i += 2
            else:
                if ch == quote: quote = None
                i += 1
        elif ch in "\"'":
            quote = ch; uncommented.append(ch); i += 1
        elif css.startswith("/*", i):
            end = css.find("*/", i + 2)
            i = len(css) if end < 0 else end + 2
        else:
            uncommented.append(ch); i += 1
    css = "".join(uncommented)
    rules: list[dict] = []

    def split_top(text: str, delimiter: str) -> list[str]:
        out, start, paren, bracket = [], 0, 0, 0
        quote = None
        for i, ch in enumerate(text):
            if quote:
                if ch == quote and (i == 0 or text[i - 1] != "\\"): quote = None
            elif ch in "\"'": quote = ch
            elif ch == "(": paren += 1
            elif ch == ")": paren -= 1
            elif ch == "[": bracket += 1
            elif ch == "]": bracket -= 1
            elif ch == delimiter and paren == 0 and bracket == 0:
                out.append(text[start:i]); start = i + 1
        out.append(text[start:])
        return out

    def compounds_for(selector: str) -> list[str]:
        compounds, chunk, paren, bracket, quote = [], "", 0, 0, None
        for i, ch in enumerate(selector):
            if quote:
                chunk += ch
                if ch == quote and (i == 0 or selector[i - 1] != "\\"): quote = None
            elif ch in "\"'": quote = ch; chunk += ch
            elif ch == "(": paren += 1; chunk += ch
            elif ch == ")": paren -= 1; chunk += ch
            elif ch == "[": bracket += 1; chunk += ch
            elif ch == "]": bracket -= 1; chunk += ch
            elif paren == 0 and bracket == 0 and (ch.isspace() or ch in ">+~"):
                if chunk.strip(): compounds.append(chunk.strip()); chunk = ""
            else: chunk += ch
        if chunk.strip(): compounds.append(chunk.strip())
        return compounds

    def declarations_for(parts: list[str]) -> tuple[dict, list[tuple[str, str]]]:
        declarations, pairs = {}, []
        for decl in parts:
            pair = split_top(decl, ":")
            if len(pair) >= 2:
                prop = pair[0].strip().lower()
                value = ":".join(pair[1:]).strip()
                value = re.sub(r"\s*!\s*important\s*$", "", value, flags=re.I)
                value = re.sub(r"\s+", " ", value.strip()).lower()
                declarations[prop] = value; pairs.append((prop, value))
        return declarations, pairs

    def emit(selectors: list[str], contexts: tuple[str, ...], parts: list[str]) -> None:
        declarations, pairs = declarations_for(parts)
        if not pairs: return
        for selector in selectors:
            compounds = compounds_for(selector)
            rules.append({"context": " ".join(contexts), "selector": " ".join(compounds),
                          "compounds": compounds, "declarations": declarations,
                          "declaration_pairs": pairs})

    def parse_block(text: str, contexts: tuple[str, ...] = (), parents: list[str] | None = None) -> None:
        pos, pending = 0, []
        while pos < len(text):
            while pos < len(text) and (text[pos].isspace() or text[pos] == ";"): pos += 1
            if pos >= len(text): break
            start, paren, bracket, quote = pos, 0, 0, None
            while pos < len(text):
                ch = text[pos]
                if quote:
                    if ch == quote and (pos == 0 or text[pos - 1] != "\\"): quote = None
                elif ch in "\"'": quote = ch
                elif ch == "(": paren += 1
                elif ch == ")": paren -= 1
                elif ch == "[": bracket += 1
                elif ch == "]": bracket -= 1
                elif ch in "{};" and paren == 0 and bracket == 0: break
                pos += 1
            prelude = re.sub(r"\s+", " ", text[start:pos].strip())
            delim = text[pos] if pos < len(text) else ""
            if delim == ";":
                if parents is not None and prelude and not prelude.startswith("@"): pending.append(prelude)
                pos += 1; continue
            if delim != "{":
                if parents is not None and prelude and not prelude.startswith("@"): pending.append(prelude)
                break
            end, depth, body_quote = pos + 1, 1, None
            while end < len(text) and depth:
                ch = text[end]
                if body_quote:
                    if ch == "\\":
                        end += 2
                        continue
                    if ch == body_quote: body_quote = None
                elif ch in "\"'": body_quote = ch
                elif ch == "{": depth += 1
                elif ch == "}": depth -= 1
                end += 1
            body = text[pos + 1:end - 1]
            if prelude.startswith("@"):
                at_name = re.match(r"@[\w-]+", prelude)
                name = at_name.group(0).lower() if at_name else ""
                if name in {"@media", "@supports", "@container", "@layer", "@scope"}:
                    if parents is not None: emit(parents, contexts, pending); pending = []
                    parse_block(body, contexts + (prelude,), parents)
            else:
                selectors = [part.strip() for part in split_top(prelude, ",") if part.strip()]
                if parents is not None:
                    emit(parents, contexts, pending); pending = []
                    resolved = []
                    for parent in parents:
                        for nested in selectors:
                            resolved.append(re.sub(r"&", f":is({parent})", nested) if "&" in nested else parent + " " + nested)
                    parse_block(body, contexts, resolved)
                else: parse_block(body, contexts, selectors)
            pos = end
        if parents is not None: emit(parents, contexts, pending)

    parse_block(css)
    return rules


def _ring_parse_css_plain(css: str) -> list[dict]:
    css = re.sub(r"/\*[\s\S]*?\*/", "", css)
    rules: list[dict] = []

    def split_top(text: str, delimiter: str) -> list[str]:
        out, start, paren, bracket = [], 0, 0, 0
        quote = None
        for i, ch in enumerate(text):
            if quote:
                if ch == quote and (i == 0 or text[i - 1] != "\\"): quote = None
            elif ch in "\"'": quote = ch
            elif ch == "(": paren += 1
            elif ch == ")": paren -= 1
            elif ch == "[": bracket += 1
            elif ch == "]": bracket -= 1
            elif ch == delimiter and paren == 0 and bracket == 0:
                out.append(text[start:i]); start = i + 1
        out.append(text[start:])
        return out

    def compounds_for(selector: str) -> list[str]:
        compounds, chunk, paren, bracket, quote = [], "", 0, 0, None
        for i, ch in enumerate(selector):
            if quote:
                chunk += ch
                if ch == quote and (i == 0 or selector[i - 1] != "\\"): quote = None
            elif ch in "\"'": quote = ch; chunk += ch
            elif ch == "(": paren += 1; chunk += ch
            elif ch == ")": paren -= 1; chunk += ch
            elif ch == "[": bracket += 1; chunk += ch
            elif ch == "]": bracket -= 1; chunk += ch
            elif paren == 0 and bracket == 0 and (ch.isspace() or ch in ">+~"):
                if chunk.strip(): compounds.append(chunk.strip()); chunk = ""
            else: chunk += ch
        if chunk.strip(): compounds.append(chunk.strip())
        return compounds

    def declarations_for(parts: list[str]) -> tuple[dict, list[tuple[str, str]]]:
        declarations, pairs = {}, []
        for decl in parts:
            pair = split_top(decl, ":")
            if len(pair) >= 2:
                prop = pair[0].strip().lower()
                value = ":".join(pair[1:]).strip()
                value = re.sub(r"\s*!\s*important\s*$", "", value, flags=re.I)
                value = re.sub(r"\s+", " ", value.strip()).lower()
                declarations[prop] = value; pairs.append((prop, value))
        return declarations, pairs

    def emit(selectors: list[str], contexts: tuple[str, ...], parts: list[str]) -> None:
        declarations, pairs = declarations_for(parts)
        if not pairs: return
        for selector in selectors:
            compounds = compounds_for(selector)
            rules.append({"context": " ".join(contexts), "selector": " ".join(compounds),
                          "compounds": compounds, "declarations": declarations,
                          "declaration_pairs": pairs})

    def parse_block(text: str, contexts: tuple[str, ...] = (), parents: list[str] | None = None) -> None:
        pos, pending = 0, []
        while pos < len(text):
            while pos < len(text) and (text[pos].isspace() or text[pos] == ";"): pos += 1
            if pos >= len(text): break
            start, paren, bracket, quote = pos, 0, 0, None
            while pos < len(text):
                ch = text[pos]
                if quote:
                    if ch == quote and text[pos - 1] != "\\": quote = None
                elif ch in "\"'": quote = ch
                elif ch == "(": paren += 1
                elif ch == ")": paren -= 1
                elif ch == "[": bracket += 1
                elif ch == "]": bracket -= 1
                elif ch in "{};" and paren == 0 and bracket == 0: break
                pos += 1
            prelude = re.sub(r"\s+", " ", text[start:pos].strip())
            delim = text[pos] if pos < len(text) else ""
            if delim == ";":
                if parents is not None and prelude and not prelude.startswith("@"): pending.append(prelude)
                pos += 1; continue
            if delim != "{":
                if parents is not None and prelude and not prelude.startswith("@"): pending.append(prelude)
                break
            end, depth = pos + 1, 1
            while end < len(text) and depth:
                if text[end] == "{": depth += 1
                elif text[end] == "}": depth -= 1
                end += 1
            body = text[pos + 1:end - 1]
            if prelude.startswith("@"):
                at_name = re.match(r"@[\w-]+", prelude)
                name = at_name.group(0).lower() if at_name else ""
                if name in {"@media", "@supports", "@container", "@layer", "@scope"}:
                    if parents is not None: emit(parents, contexts, pending); pending = []
                    parse_block(body, contexts + (prelude,), parents)
            else:
                selectors = [part.strip() for part in split_top(prelude, ",") if part.strip()]
                if parents is not None:
                    emit(parents, contexts, pending); pending = []
                    resolved = []
                    for parent in parents:
                        for nested in selectors:
                            resolved.append(re.sub(r"&", f":is({parent})", nested) if "&" in nested else parent + " " + nested)
                    parse_block(body, contexts, resolved)
                else: parse_block(body, contexts, selectors)
            pos = end
        if parents is not None: emit(parents, contexts, pending)

    parse_block(css)
    return rules


def _ring_mentions(compound: str) -> bool:
    out, i = [], 0
    while i < len(compound):
        match = re.match(r":(?:not|has)\(", compound[i:], re.I)
        if match:
            depth, j, quote = 1, i + match.end(), None
            while j < len(compound) and depth:
                ch = compound[j]
                if quote:
                    if ch == quote and compound[j - 1] != "\\": quote = None
                elif ch in "\"'": quote = ch
                elif ch == "(": depth += 1
                elif ch == ")": depth -= 1
                j += 1
            i = j
        else:
            out.append(compound[i]); i += 1
    compound = "".join(out)
    if re.search(r"\.ring(?![\w-])", compound): return True
    for attr in re.findall(r"\[([^\]]+)\]", compound):
        if re.match(r"\s*class\s*(?:~=|\*=|\^=|\$=|\|=|=)", attr, re.I) and re.search(r"\bring\b", attr, re.I):
            return True
    return False


def _ring_contract_violations_for_rules(css_text: str, rules: list[dict]) -> list[str]:
    relevant = []
    for rule in rules:
        compounds = rule["compounds"]
        mentions = [_ring_mentions(c) for c in compounds]
        subject = compounds[-1] if compounds else ""
        if mentions and mentions[-1]: kind = "container"
        elif any(mentions[:-1]) and re.match(r"^(?:svg|circle|path|g|use|line|rect)(?![\w-])", subject): kind = "graphic"
        elif any(mentions[:-1]): kind = "label"
        else: continue
        rule["kind"] = kind
        relevant.append(rule)

    violations = []
    def issue(category: str, message: str) -> None:
        violations.append(f"{category}: {message}")
    seen = set()
    base_count = label_count = graphic_count = 0
    container_bad = re.compile(r"^(?:width|height|inline-size|block-size|min-(?:width|height|inline-size|block-size)|max-(?:width|height|inline-size|block-size)|aspect-ratio|transform|scale|rotate|translate|zoom|padding(?:-|$)|border(?:-|$)|.*-width|box-sizing|display|font-size|font)$")
    graphic_bad = re.compile(r"^(?:width|height|.*-size|min-.*|max-.*|aspect-ratio|transform|scale|rotate|translate|zoom|position|inset|top|right|bottom|left)$")
    for r in relevant:
        selector, context, d, kind = r["selector"], r["context"], r["declarations"], r["kind"]
        for prop, _ in r["declaration_pairs"]:
            key = (context, selector, prop)
            if key in seen: issue("duplicate", f"{context} {selector} {prop}")
            seen.add(key)
        if "--scale" in d: issue("scale-token", f"{selector} sets --scale")
        if kind == "container":
            base = selector == ".ring" and not context
            if base:
                base_count += 1
                base_expected = {"--size": "62px", "--ring-label": "calc(18px * var(--scale))", "width": "var(--size)", "height": "var(--size)", "position": "relative", "display": "grid", "place-items": "center", "flex": "none"}
                if d != base_expected:
                    issue("base", "base .ring declarations differ from the exact accepted rule")
            for prop, value in d.items():
                if container_bad.fullmatch(prop) and not (base and ((prop == "display") or (prop == "width" and d.get("width") == "var(--size)") or (prop == "height" and d.get("height") == "var(--size)"))):
                    issue("base" if base and prop in {"display", "position", "place-items"} else "geometry", f"container {selector} sets forbidden {prop}")
                if prop == "flex" and value not in {"none", "0 0 auto"}: issue("flex", f"container {selector} has forbidden flex:{value}")
                if prop == "flex-grow" and value != "0": issue("flex", f"container {selector} has forbidden flex-grow:{value}")
                if prop == "flex-shrink" and value != "0": issue("flex", f"container {selector} has forbidden flex-shrink:{value}")
                if prop == "flex-basis" and value != "auto": issue("flex", f"container {selector} has forbidden flex-basis:{value}")
                if prop.startswith("flex-") and prop not in {"flex-grow", "flex-shrink", "flex-basis", "flex-direction", "flex-wrap", "flex-flow"}:
                    issue("flex", f"container {selector} has forbidden {prop}")
                if prop in {"flex-direction", "flex-wrap", "flex-flow"}: continue
                if not base and prop not in {"--size", "--ring-label", "flex", "flex-grow", "flex-shrink", "flex-basis"} and not container_bad.fullmatch(prop):
                    issue("unowned", f"container {selector} has unowned declaration {prop}")
        elif kind == "label":
            if "font-size" in d or "font" in d:
                if selector != ".ring strong" or context or d.get("font-size") != "var(--ring-label)" or "font" in d:
                    issue("label-font", f"label {selector} has unowned font sizing")
                else: label_count += 1
            for prop, value in d.items():
                if prop in {"zoom", "scale", "--ring-label", "--size"}: issue("label-other", f"label {selector} sets forbidden {prop}")
                if prop == "transform" and value != "none" and not re.fullmatch(r"(?:translate|translatex|translatey)\([^)]*\)", value): issue("label-other", f"label {selector} has forbidden transform")
        elif kind == "graphic":
            if selector == ".ring svg" and not context:
                graphic_count += 1
                expected = {"position": "absolute", "width": "100%", "height": "100%", "transform": "rotate(-90deg)", "inset": "0"}
                if d != expected: issue("graphic", ".ring svg differs from accepted graphic rule")
            elif any(graphic_bad.fullmatch(prop) for prop in d):
                issue("graphic", f"graphic {selector} sets geometry")
    if base_count != 1: issue("count", f"expected one base container rule, found {base_count}")
    if label_count != 1: issue("count", f"expected one label size rule, found {label_count}")
    if graphic_count != 1: issue("count", f"expected one graphic rule, found {graphic_count}")
    return violations


def ring_contract_violations(css_text: str) -> list[str]:
    """Return stable, deduplicated violations from both historical CSS parsers."""
    violations = _ring_contract_violations_for_rules(css_text, _ring_parse_css(css_text))
    for violation in _ring_contract_violations_for_rules(css_text, _ring_parse_css_plain(css_text)):
        if violation not in violations:
            violations.append(violation)
    return violations


def test_ring_contract_holds_in_tokens_css() -> None:
    css = TOKENS_CSS.read_text(encoding="utf-8")
    v = ring_contract_violations(css)
    assert v == [], v


def test_ring_parser_rule_counts_on_real_tokens_css() -> None:
    css = (MC / "tokens.css").read_text(encoding="utf-8")
    assert len(_ring_parse_css(css)) == 1380
    assert len(_ring_parse_css_plain(css)) == 1380


RING_TOKEN_EXPECTED = [
    ("", ".ring", (("--size", "62px"), ("--ring-label", "calc(18px * var(--scale))"))),
    ("", ".ring.sm", (("--size", "44px"),)),
    ("", ".ring.lg", (("--size", "88px"),)),
    ("", ".project-title .ring", (("--size", "55px"), ("--ring-label", "17px"))),
    ("", ".directory-row .ring", (("--size", "58px"),)),
    ("", ".metric-summary .ring", (("--size", "85px"),)),
    ("", ".task-inspector .ring", (("--size", "70px"),)),
    ("", ".ring.sm", (("--ring-label", "calc(13px * var(--scale))"),)),
    ("", ".ring.lg", (("--ring-label", "calc(26px * var(--scale))"),)),
    ("", ".ring.unknown", (("--ring-label", "calc(22px * var(--scale))"),)),
    ("@media(max-width:1100px) and (min-width:761px)", ".metrics .ring", (("--size", "46px"), ("--ring-label", "14px"))),
    ("@media(max-width:1100px) and (min-width:761px)", ".project-title .ring", (("--size", "42px"), ("--ring-label", "14px"))),
    ("@media(max-width:1100px) and (min-width:761px)", ".directory-row .ring", (("--size", "45px"),)),
    ("@media(max-width:1100px) and (min-width:761px)", ".task-inspector .ring", (("--size", "60px"),)),
    ("@media(max-width:1100px) and (min-width:761px)", ".provider-heading .ring", (("--size", "65px"),)),
    ("@media(max-width:760px)", ".metrics .ring", (("--size", "43px"), ("--ring-label", "13px"))),
    ("@media(max-width:760px)", ".project-title .ring", (("--size", "56px"), ("--ring-label", "18px"))),
    ("@media(max-width:760px)", ".directory-row .ring", (("--size", "52px"),)),
    ("@media(max-width:760px)", ".metric-summary .ring", (("--size", "72px"), ("--ring-label", "23px"))),
    ("@media(max-width:760px)", ".provider-heading .ring", (("--size", "70px"),)),
    ("", ".mission-acceptance .ring", (("--size", "66px"),)),
    ("@media(max-width:760px)", ".mission-acceptance .ring", (("--size", "64px"),)),
    ("@media(max-width:1100px) and (min-width:761px)", ".provider-heading .ring", (("--ring-label", "calc(20px * var(--scale))"),)),
    ("@media(max-width:760px)", ".provider-heading .ring", (("--ring-label", "calc(22px * var(--scale))"),)),
]


def test_ring_tokens_match_accepted_sizes() -> None:
    actual = []
    for r in _ring_parse_css(TOKENS_CSS.read_text(encoding="utf-8")):
        compounds = r["compounds"]
        if compounds and _ring_mentions(compounds[-1]) and ("--size" in r["declarations"] or "--ring-label" in r["declarations"]):
            actual.append((r["context"], r["selector"], tuple((k, v) for k, v in r["declarations"].items() if k in {"--size", "--ring-label"})))
    assert actual == RING_TOKEN_EXPECTED


def test_ring_contract_mutations_fail_production_tests(monkeypatch, tmp_path) -> None:
    real = TOKENS_CSS.read_text(encoding="utf-8")
    real_path = tmp_path / "real.css"
    real_path.write_text(real, encoding="utf-8")
    monkeypatch.setattr(__import__(__name__, fromlist=["TOKENS_CSS"]), "TOKENS_CSS", real_path)
    test_ring_contract_holds_in_tokens_css()
    test_ring_tokens_match_accepted_sizes()
    module = __import__(__name__, fromlist=["TOKENS_CSS"])
    selectors = [".ring", ".lg.ring", "div.ring", ":where(.ring)", ".metrics .ring", ".ring:not(.x)", "[class~=ring]"]
    decls = ["flex:auto", "flex:initial", "flex:0", "flex:1", "flex:0 1 auto", "flex:1 0 auto", "flex:0 0 0", "flex:unset", "flex:inherit", "flex:revert-layer", "flex-shrink:1", "flex-grow:1", "flex-basis:0", "flex-basis:0%", "min-width:0", "max-width:30px", "width:40px", "height:40px", "inline-size:40px", "min-inline-size:0", "aspect-ratio:2", "transform:scale(.5,1)", "scale:.5", "zoom:.5", "padding:4px", "display:inline", "FLEX:1", "flex:1!important", "--scale:.5"]
    mutations = []
    for sel in selectors:
        for decl in decls:
            prop = decl.split(":", 1)[0].lower()
            category = "flex" if prop.startswith("flex") else "scale-token" if prop == "--scale" else ("base" if sel == ".ring" and prop == "display" else "geometry")
            mutations.append((f"{sel}{{{decl}}}", category, True))
    specific = [
        (".metrics .ring strong{font-size:9px}", "label-font"), (".ring>strong{font-size:9px}", "label-font"),
        (".ring strong{font:9px sans-serif}", "label-font"), (".ring strong{--ring-label:9px}", "label-other"),
        (".ring strong{transform:scale(.5)}", "label-other"), (".ring *{zoom:.5}", "label-other"),
        (".ring svg{width:50%}", "graphic"), (".ring svg{transform:scale(1,.5)}", "graphic"),
        (".ring /**/ strong{font-size:9px}", "label-font"), (".ring{--size:62px}", "duplicate"),
        (".ring.sm{--size:44px}", "duplicate"), (".metrics .ring{color:red}", "unowned"),
        (".ring strong{--scale:.5}", "scale-token"),
        (".ring{& strong{font-size:9px}}", "label-font"),
        (".ring{&.sm{flex:1}}", "flex"),
            (real.replace(".ring svg{position:absolute;width:100%;height:100%;transform:rotate(-90deg);inset:0}", ".ring svg{position:absolute;width:100%;height:100%;transform:rotate(-80deg);inset:0}", 1), "graphic"),
            (real.replace(";display:grid;place-items:center;flex:none}", ";display:inline;place-items:center;flex:none}", 1), "base"),
            (real.replace(";display:grid;place-items:center;flex:none}", ";display:contents;place-items:center;flex:none}", 1), "base"),
            (real.replace(";position:relative;display:grid;", ";position:static;display:grid;", 1), "base"),
            (real.replace(";display:grid;place-items:center;flex:none}", ";display:grid;flex:none}", 1), "base"),
        ("@layer x;.ring{flex:auto}", "flex"), ("@import url(x.css);.metrics .ring{width:20px}", "geometry"),
        (".metrics{.ring{flex:auto}}", "flex"), (".metrics{& .ring{min-width:0}}", "geometry"),
        (".metrics{&.ring{width:1px}}", "geometry"), (".ring{@media(max-width:400px){flex:auto}}", "flex"),
        ("@scope (.metrics){.ring{flex:auto}}", "flex"), (".ring{strong{font-size:9px}}", "label-font"),
        (".ring{ circle{transform:scale(.5)}}", "graphic"),
        (r'.x{font-family:a\"b}.metrics .ring{flex:1}', "flex"),
        (r".x{font-family:a\'b}.metrics .ring{flex:1}", "flex"),
        ('.x{content:"abc\n}.metrics .ring{flex:1}', "flex"),
        (".x{content:'abc\n}\n.metrics .ring{flex:1}\n", "flex"),
        (".x{background:url(a'b)}.metrics .ring{flex:1}", "flex"),
        ('.x{background:url(a"b)}.metrics .ring{flex:1}', "flex"),
    ]
    mutations.extend((rule, category, True) for rule, category in specific)
    for selector, category in ((".ring", "count"), (".ring strong", "count"), (".ring svg", "count")):
        match = re.search(re.escape(selector) + r"\{[^}]*\}", real)
        assert match, f"pinned CSS rule found for {selector}"
        mutations.append((real[:match.start()] + real[match.end():], category, False))
    mutations.extend((rule, category, False) for rule, category in [
        ('.x{content:"}"}.metrics .ring{flex:1}', "flex"),
        ('.x{content:"/*"}.metrics .ring{flex:1}.y{content:"*/"}', "flex"),
        (".x{content:'{'}.metrics .ring{flex:1}", "flex"),
        (r'.x{content:"\\"}.metrics .ring{flex:1}', "flex"),
        (r".x{content:'\\'}.metrics .ring{flex:1}", "flex"),
        (r'.x{content:"C:\\"}.metrics .ring{flex:1}', "flex"),
        (r'.x{content:"\\"}/* c */.metrics .ring{flex:1}', "flex"),
    ])
    escaped_backslash_rules = {
        r'.x{content:"\\"}.metrics .ring{flex:1}',
        r".x{content:'\\'}.metrics .ring{flex:1}",
        r'.x{content:"C:\\"}.metrics .ring{flex:1}',
        r'.x{content:"\\"}/* c */.metrics .ring{flex:1}',
    }
    for rule, category, allow_media in mutations:
        full_css = category == "count" or rule.startswith(real[:80])
        allow_media = allow_media and rule not in {".ring{--size:62px}", ".ring.sm{--size:44px}"}
        variants = (rule, "@media(max-width:400px){" + rule + "}") if allow_media and not full_css else (rule,)
        for wrapped in variants:
            path = tmp_path / "mutated.css"
            mutated = wrapped if full_css else real + "\n" + wrapped
            path.write_text(mutated, encoding="utf-8")
            monkeypatch.setattr(module, "TOKENS_CSS", path)
            union = set(ring_contract_violations(mutated))
            plain = set(_ring_contract_violations_for_rules(mutated, _ring_parse_css_plain(mutated)))
            quote_aware = set(_ring_contract_violations_for_rules(mutated, _ring_parse_css(mutated)))
            assert plain <= union, ("plain parser violations omitted from union", wrapped, plain - union)
            assert quote_aware <= union, ("quote-aware parser violations omitted from union", wrapped, quote_aware - union)
            try: test_ring_contract_holds_in_tokens_css()
            except AssertionError: pass
            else: raise AssertionError("production ring test accepted mutation: " + ("in-place real CSS mutation" if full_css else wrapped))
            required_category = "geometry" if wrapped.startswith("@media") and category == "base" else category
            assert any(v.startswith(required_category + ":") for v in union), (wrapped, required_category, union)
            if rule in escaped_backslash_rules:
                parsed = _ring_parse_css(path.read_text(encoding="utf-8"))
                assert any(r["selector"] == ".metrics .ring" and r["declarations"].get("flex") == "1" for r in parsed), (
                    "escaped-backslash fixture preserves the following rule", rule
                )
    negatives = ['.x{content:"}"}', r'.x{content:"\\"}', ".x:not(.ring){width:10px}", ".ring-stack{width:10px;flex:1}", ".ring-label{font-size:9px}", ".panel:has(.ring){flex:1}", ".metrics .ring.ring-label-outside strong{transform:translateX(-50%)}", "@layer x;.ring-stack{flex:1}", ".metrics{.ring-stack{width:10px}}", "@scope (.metrics){.ring-label{font-size:9px}}", r'.x{font-family:a\"b}', ".x{background:url(a'b)}"]
    for rule in negatives:
        path = tmp_path / "negative.css"; path.write_text(real + "\n" + rule, encoding="utf-8")
        monkeypatch.setattr(module, "TOKENS_CSS", path)
        test_ring_contract_holds_in_tokens_css()
    path = tmp_path / "pinned.css"; path.write_text(real.replace("--ring-label:17px", "--ring-label:9px", 1), encoding="utf-8")
    monkeypatch.setattr(module, "TOKENS_CSS", path)
    with pytest.raises(AssertionError): test_ring_tokens_match_accepted_sizes()

    app_real = APP_JS.read_text(encoding="utf-8")
    app_path = tmp_path / "app.js"
    app_path.write_text(app_real, encoding="utf-8")
    monkeypatch.setattr(module, "APP_JS", app_path)
    test_ring_fit_hooks_are_wired()
    hook_mutations = [
        app_real.replace("    C.fitRingLabels(document);\n  }\n\n  /* --- transport badge", "  }\n\n  /* --- transport badge", 1),
        app_real.replace("    C.fitRingLabels($('#dialog-body'));\n", "", 1),
        app_real.replace("    global.addEventListener('resize', () => {", "    /* removed resize fit */\n    global.addEventListener('resize', () => {", 1).replace("        C.fitRingLabels(document);\n      });", "        /* no fit */\n      });", 1),
        app_real.replace("        ringFitFrame = null;\n", "", 1),
        app_real.replace("      if (ringFitFrame !== null) return;", "      if (false) return;", 1),
    ]
    for mutated_app in hook_mutations:
        app_path.write_text(mutated_app, encoding="utf-8")
        with pytest.raises(AssertionError): test_ring_fit_hooks_are_wired()


def test_ring_fit_hooks_are_wired() -> None:
    app = APP_JS.read_text(encoding="utf-8")
    render = re.search(r"function render\(\) \{([\s\S]*?)\n  \}", app)
    assert render, "render() body found"
    render_body = render.group(1).rstrip()
    assert re.search(r"updateAppearanceReadout\(\);[^\S\n]*\/\*[^\n]*\*\/\s*C\.fitRingLabels\(document\);\s*$", render_body), "render() ends with fit after readout"
    assert re.search(r"setHTML\(\$\('#dialog-body'\), bodyHTML\);\s*C\.fitRingLabels\(\$\('#dialog-body'\)\);", app), "dialog body fit immediately follows setHTML"
    resize = re.search(r"addEventListener\('resize',\s*\(\)\s*=>\s*\{([\s\S]*?)\n\s*\}\);", app)
    assert resize and "requestAnimationFrame" in resize.group(1) and "C.fitRingLabels(document)" in resize.group(1), "resize fitting is frame-coalesced behind pending guard"
    assert re.search(r"if\s*\(ringFitFrame\s*!==\s*null\)\s*return\s*;", resize.group(1)), "resize listener returns while a fit frame is pending"
    callback_start = resize.group(1).find("requestAnimationFrame(() => {")
    fit_at = resize.group(1).find("C.fitRingLabels(document);", callback_start)
    reset_at = resize.group(1).find("ringFitFrame = null;", callback_start)
    assert callback_start >= 0 and reset_at > callback_start and fit_at > reset_at, "animation frame clears its guard before fitting"
