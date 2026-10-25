"""Software-unit wrapper for the dashboard page's own production functions.

The oracles live in ``dashboard_ui_oracles.js`` and run on the Node runtime with
Node builtin modules only (``fs``/``vm``/``assert`` — no packages, no installs).
They load the real inline script out of
``tools/dashboard.html`` unmodified into a ``vm`` sandbox with a minimal DOM
collaborator and drive the page's production entry points — the initial HTTP
intake path, the SSE snapshot handler, the render/filter/panel reconciliation
and the single ticking timer — plus the frozen pure helper surface the page
publishes. No browser is launched and no socket is opened: this is software
unit testing, not computer/browser UI automation, and it is NOT a visual or
Safari acceptance and NOT an integration claim.

The executable comes from the shared ``node_runtime`` resolver; when no usable
runtime is present the run fails with that resolver's diagnostic instead of
skipping, because the coverage this wrapper exists for cannot be substituted.
"""

import re
import subprocess
from pathlib import Path

from node_runtime import node_executable

REPO = Path(__file__).resolve().parents[2]
ORACLE = Path(__file__).resolve().with_name("dashboard_ui_oracles.js")
PAGE = REPO / "tools" / "dashboard.html"


def _run_oracle() -> subprocess.CompletedProcess:
    assert ORACLE.is_file(), f"oracle script missing: {ORACLE}"
    assert PAGE.is_file(), f"dashboard page missing: {PAGE}"
    return subprocess.run(
        [node_executable(), str(ORACLE)],
        cwd=str(REPO), capture_output=True, text=True, timeout=300,
    )


def test_dashboard_ui_oracles_execute_the_page_and_pass():
    done = _run_oracle()
    out = (done.stdout or "") + (done.stderr or "")
    assert done.returncode == 0, f"oracle failed (exit {done.returncode}):\n{out}"
    assert "ORACLE SUMMARY:" in done.stdout, f"oracle produced no summary:\n{out}"
    assert ", 0 failed" in done.stdout, f"oracle reported failures:\n{out}"
    print(done.stdout)  # verbatim per-check evidence for the run log


def test_the_oracle_is_not_vacuous():
    """A pass must come from real executed checks, not from an empty run.

    The guard is explicit about WHAT must have run, not merely how many: every
    declared-worker oracles must appear as executed checks (a scenario
    silently left unregistered, skipped or renamed would otherwise leave the
    count looking healthy), the original 51 scenario checks must still execute,
    the 72 pre-redesign checks must keep their discriminating power, and the 16
    new black-capability checks (mission control / data health and
    project verification view — including the regression that a real
    selection retires the no-selection panel so no false empty state sits
    above the selected project, and the honest-loss check that a selected
    project leaving the snapshot leaves an honest empty state with no phantom
    disclosure or card) must execute too, for 88 in total — plus the
    nine numeric-fidelity checks (exact wire digits beyond 2^53-1, the
    safe-integer boundary itself, unsafe exact sums of individually safe
    counts, and the count-only scope of the rule), for 97 in total — plus the
    eleven live-control-identity and verification-target-identity regressions
    (stable Data Health disclosure node/open state/focus, in-place
    repaint, control retarget/removal/return with one listener — the navigation
    precondition encodes the deliberate explicit-navigation decision that a
    real back closes the restored disclosure) and the anchor checks
    (injective, DOM-safe, bounded anchors over the registry grammar and
    hostile ids, checked method-independently and against the page's actual
    <details> targets), for 108 in total — plus the six focus-attachment
    regressions: the collaborator DOM now models real-browser focus
    loss (detaching a node takes activeElement with it when the focused
    element is that node or any descendant of it, and every true detachment
    is logged), so a same-target or changed-target snapshot update must keep
    the focused next-decision control AND its ancestors attached and
    focused, the disappearing action must remove exactly the control and
    drop focus honestly with no phantom, and the returning action must
    reattach the same node without resurrecting focus, for 114 in total —
    plus the eight running-focus order-reconciliation checks (an
    unchanged order re-appends nothing, a real reorder moves other cards
    around the focused one, insert/remove leave the focused open card in
    place, the disappearing project loses focus honestly, a four-project
    reorder reuses every card without moving the focused one, the anchors
    retarget to the current card, and a two-card swap is one move), for 122
    in total — plus the seven visual-refinement checks (the count-gated
    progress ring paints only established counts at the bar's own percentage,
    established zero/complete paint themselves, unknown and
    beyond-exact-range counts draw no graphic at all, the verification-view
    grid keeps the native summary first with its six sections in one stable
    wrapper that survives a live update with focus/open state/filter intact,
    and the verbose methodology lives in the footer), for 129 in total — plus
    the twelve destination-architecture checks (persistent
    six-destination rail listing only real implemented views in a bijection
    with the view sections, focus handed to
    the destination heading, back-to-overview return, overview rows painting
    the count-gated ring and segmented stage bar only from established counts,
    the verification control routing to the dedicated Verification destination
    with the project's own disclosure node moved rather than recreated, its
    native summary focused, no false empty state beside a real selection, and
    a working back that restores the same node closed by deliberate
    explicit-navigation decision, Activity listing only declared
    timestamped events and stating absence concisely, Capacity presenting
    windows independently with no summing, registry tier kept distinct from
    observed worker readings, critical source refusals reachable from every
    view via the Data Health badge while the transport indicator stays
    separate, no fake authority controls, and navigation state surviving a
    live update), for 142 in total — plus the one declared-progress-scope
    check P1 (WebKit proof showed the Overview progress region carried only
    the percent, closed/required and work counts, so a ring under a project
    title could be misread as whole-release completion; the region must carry
    the ACTUAL source-declared scope label beside the count/ring, never a
    whole-release claim, a concise honest fallback when no label was
    declared, and unsafe/unknown counts must still draw no ring), for 143
    in total — plus the ten monochrome-refinement checks VS1–VS6 (the
    overview visual summary: the compositionBar safe-denominator gate
    refusing unknown components, zero totals and unsafe exact sums; the
    four DISTINCT summary cells each carrying its own not-completion
    caveat; exact source-coverage counts over the registered-source
    population with paint derived from the same counts; the unknown
    REFUSAL — incomplete work totals withhold the bar as one concise
    sentence, never a false-zero graphic or repeated UNKNOWN tiles;
    per-project bounded bars only where counts are established at their
    own declared denominator; and the verification state strip plus
    verbatim task/evidence status groups that are never re-labelled as
    passed tests or reviews, with the technical reading basis collapsed
    by default) and MO1–MO4 (monochrome default with live/fresh/waiting/
    unknown states on the white/grey scale, restrained semantic colour
    surviving only for genuinely critical readings while Data Health keeps
    its warnings accessible, the proven minmax(0,1fr) mobile grid track
    fix with no overflow-clipping disguise and the 160px desktop rail
    intact, and the reference palette plus the white/grey composition
    grammar), for 153 in total — plus the fifteen aggregate-authority
    checks AD1–AD15 of the targeted repair round: a GLOBAL work composition
    is withheld whenever ANY project leaves a component unknown, so a known
    subset can never pose as the whole population (while established
    populations keep their charts and per-project charts stay explicitly
    scoped); an unsafe exact sum is its own distinct refusal; the empty
    registry, incomplete coverage, unsafe sums and a GENUINE KNOWN ZERO are
    distinct concise states in BOTH the overview aggregate and each project's
    own verification strip and row — an established zero states its zero
    counts and never borrows the unknown/incomplete/unavailable wording, and
    no percentage is drawn over a zero denominator; and the overview density
    contract holds (refusals and project rows leading, the 2x2 summary grid,
    the secondary readings fully present inside one native collapsed
    disclosure, and the type/graphic floors) — plus the two combined-
    denominator checks AD14/AD15 of the follow-up round (ONE project
    declares individually safe counts — MAX_SAFE active plus 1 completed —
    whose exact COMBINED total leaves the safe-integer range; controls on
    the frozen production functions show every per-component premise holds
    while the combined denominator overflows, and BOTH the overview
    aggregate and the project's own verification strip refuse it as unsafe:
    no bar, the exact safe-integer range named, no established zero, no
    fabricated zero counts, no rounded total), for 168 in total.
    """
    done = _run_oracle()
    out = (done.stdout or "") + (done.stderr or "")
    match = re.search(r"ORACLE SUMMARY: (\d+)/(\d+) checks passed", done.stdout)
    assert match, f"no parsable oracle summary:\n{out}"
    ran, total = int(match.group(1)), int(match.group(2))
    assert total >= 168, f"only {total} checks ran — the oracle went vacuous:\n{out}"
    executed = re.findall(r"^(?:PASS|FAIL) (\S+) - ", done.stdout, flags=re.M)
    for wid in [f"W{i}" for i in range(1, 16)]:
        assert wid in executed, f"declared-worker oracle {wid} was not executed:\n{out}"
    scenario_ran = [e for e in executed if e.startswith("S")]
    assert len(scenario_ran) >= 51, (
        f"only {len(scenario_ran)} of the original 51 scenario checks ran:\n{out}"
    )
    for wid in [f"M{i}" for i in range(1, 11)] + [f"V{i}" for i in range(1, 7)]:
        assert wid in executed, f"black-capability oracle {wid} was not executed:\n{out}"
    for wid in [f"N{i}" for i in range(1, 10)]:
        assert wid in executed, f"numeric-fidelity oracle {wid} was not executed:\n{out}"
    for wid in [f"L{i}" for i in range(1, 7)] + [f"T{i}" for i in range(1, 6)]:
        assert wid in executed, f"live-control/target oracle {wid} was not executed:\n{out}"
    for wid in [f"F{i}" for i in range(1, 7)]:
        assert wid in executed, f"focus-attachment oracle {wid} was not executed:\n{out}"
    for wid in [f"G{i}" for i in range(1, 9)]:
        assert wid in executed, f"running-focus oracle {wid} was not executed:\n{out}"
    for wid in [f"R{i}" for i in range(1, 8)]:
        assert wid in executed, f"visual-refinement oracle {wid} was not executed:\n{out}"
    for wid in ["D1", "D2", "D3", "D4", "D5", "D6", "D7a", "D7b",
                "D8", "D9", "D10", "D11", "D12"]:
        assert wid in executed, f"destination-architecture oracle {wid} was not executed:\n{out}"
    assert "P1" in executed, f"declared-progress-scope oracle P1 was not executed:\n{out}"
    for wid in [f"VS{i}" for i in range(1, 7)]:
        assert wid in executed, f"visual-summary oracle {wid} was not executed:\n{out}"
    for wid in [f"MO{i}" for i in range(1, 5)]:
        assert wid in executed, f"monochrome/mobile-grid oracle {wid} was not executed:\n{out}"
    for wid in [f"AD{i}" for i in range(1, 16)]:
        assert wid in executed, f"aggregate-authority oracle {wid} was not executed:\n{out}"
    assert "T5probe" not in done.stdout, (
        "the temporary always-false T5probe diagnostic is still present:\n" + out
    )
    assert ran == total, f"{total - ran} checks failed:\n{out}"


def test_the_page_is_the_black_reference_design_and_stays_self_contained():
    """Presentation regression for the redesign (replaces the old layout-only
    expectations, which asserted nothing about the visual contract).

    Why replacement rather than addition: the previous suite only pinned
    structural selectors, so the founder's real white UI passed it while the
    visual acceptance failed. These checks pin the reference-derived visual
    contract (true black canvas, monochrome panels, hairline borders) and the
    self-containment rules that make the page safe to serve under the frozen
    CSP (no external font/library/CDN/network reference, no chart or image
    markup that could imply data the sources never sent), plus the accessible
    delivery requirements (viewport, reduced-motion opt-out, native disclosure
    elements for keyboard operation). Behavioral oracles are unchanged in the
    Node suite; nothing here weakens them.

    The targeted-repair round adds the overview DENSITY contract to this page
    test: the critical refusals and the project rows lead the landing view
    (the old order stacked a four-cell visual summary and a six-tile strip
    above the projects and pushed the first project row from y588 to y882 at
    1000x920), the four summary cells pair two-by-two instead of wrapping a
    lone fourth cell under a long untrusted name, and the secondary readings
    (strip, worker activity, native capacity) stay FULLY present inside ONE
    native summary-operated disclosure that ships collapsed — a real
    disclosure, never clipping or CSS-hiding.
    """
    page = PAGE.read_text(encoding="utf-8")

    # reference palette, measured from docs/mission-control-reference/*.svg
    assert "--bg:#000000" in page, "canvas is not true black (#000000)"
    assert "--panel:#0c0c0c" in page and "--panel2:#111111" in page, \
        "monochrome panel surfaces drifted from #0c0c0c/#111111"
    assert "--line:#2b2b2b" in page, "hairline border color drifted from #2b2b2b"
    assert "background:#000000" in page, "body must paint the black canvas itself"

    # self-contained: no network, font, library or media fetch of any kind
    for forbidden in ("http://", "https://", "@import", "url(", "<svg", "<canvas",
                      "<img", "<iframe", "<link", "<video", "<audio"):
        assert forbidden not in page, f"external/media markup appeared: {forbidden}"

    # accessible delivery
    assert '<meta name="viewport"' in page, "no responsive viewport meta"
    assert "prefers-reduced-motion:reduce" in page, "no reduced-motion opt-out"
    assert "prefers-contrast:more" in page, "no increased-contrast opt-out"
    # the disclosures are built by the page script (cards and Data health are
    # dynamic), so pin the native <details>/<summary> construction instead
    assert page.count("el('details'") >= 2, "keyboard-operable disclosures missing"
    assert "el('summary'" in page, "no native summary control"
    assert 'http-equiv="Content-Security-Policy"' in page, "page CSP meta was dropped"

    # the frozen live contract is still wired the same way
    for token in ("rp-live-dashboard-1", "/api/snapshot", "EventSource", "snapshot"):
        assert token in page, f"live contract token missing: {token}"
    for dom_id in ("conn", "connText", "connSub", "banners", "tiles",
                   "cards", "statePanel", "footer", "q", "fState", "fTier",
                   "fFresh", "clear", "results"):
        assert f'id="{dom_id}"' in page, f"migrated selector target missing: {dom_id}"
    for new_id in ("globalState", "nextAction"):
        assert f'id="{new_id}"' in page, f"new first-viewport anchor missing: {new_id}"

    # destination shell: a persistent rail whose entries are exactly the six
    # implemented views (the dedicated Verification destination included),
    # plus the mounts those views really render into
    assert 'id="rail"' in page and 'aria-label="Dashboard sections"' in page, \
        "persistent navigation rail missing"
    for nav_id in ("nav-overview", "nav-projects", "nav-verify", "nav-activity",
                   "nav-capacity", "nav-datahealth"):
        assert f'id="{nav_id}"' in page, f"rail destination missing: {nav_id}"
    for view_id in ("view-overview", "view-projects", "view-verify", "view-activity",
                    "view-capacity", "view-datahealth"):
        assert f'id="{view_id}"' in page, f"destination view missing: {view_id}"
    for shell_id in ("backOverview", "healthBadge", "ovRows", "activityList",
                     "capacityList", "ovAll", "viewTitle"):
        assert f'id="{shell_id}"' in page, f"shell mount missing: {shell_id}"
    for banned in ("nav-settings", "nav-release", "nav-approve",
                   "Approve release", "Release now", "Approve now"):
        assert banned not in page, f"fake authority control present: {banned}"
    for hook in ("@media (max-width:900px)", "@media (max-width:600px)"):
        assert hook in page, f"responsive hook missing: {hook}"
    # responsive geometry is bounded at the flex-item level: the horizontal
    # nav row must own its own scroll (min-width:0) and the content-header
    # badge must be shrinkable, so neither can push the document past the
    # mobile viewport — the canvas, not a clipped control, stays the width
    assert ".railnav{flex-direction:row;flex-wrap:nowrap;overflow-x:auto" in page and \
        re.search(r"\.railnav\{[^}]*min-width:0", page), \
        "the rail nav is not a bounded horizontal-scroll flex item"
    assert "max-width:100%;min-width:0;overflow-wrap:anywhere" in page, \
        "the health badge is not bounded/wrap-safe in the content header"

    # honest absence is designed in, not accidental
    assert "No established count-based progress" in page
    assert "progress not established from counts" in page
    assert "No timestamped events are declared" in page, \
        "Activity has no honest absence sentence"
    assert "never summed across authorities" in page, \
        "Capacity lost its no-summing guarantee"
    assert "No resource windows declared" in page
    assert "unknown" in page.lower()

    # overview density contract (targeted repair): the landing view leads with
    # the critical refusals and the project rows; the visual summary follows;
    # the secondary readings stay fully present inside ONE native collapsed
    # disclosure — never stacked above the projects, never clipped away
    lead_order = [page.index(f'id="{dom_id}"')
                  for dom_id in ("ovCrit", "ovRows", "ovVisual", "ovSecondary")]
    assert lead_order == sorted(lead_order), \
        "the overview no longer leads with refusals and the project rows"
    assert re.search(r'<details class="ovmore" id="ovSecondary">\s*<summary>', page), \
        "the secondary readings are not a native summary-operated disclosure"
    assert not re.search(r'<details class="ovmore"[^>]*\sopen[\s>]', page), \
        "the secondary disclosure ships forced open instead of collapsed"
    assert "minmax(212px,1fr)" not in page, \
        "the visual-summary floor that wrapped a lone fourth cell survived"
    assert re.search(r'\.vsumgrid\{[^}]*minmax\(288px,1fr\)', page), \
        "the visual summary cells no longer pair two-by-two"
    sec_open = page.index('<details class="ovmore"')
    sec_close = page.index("</details>", sec_open)
    for dom_id in ("tiles", "obsline", "ovWorkers", "ovCapList"):
        assert sec_open < page.index(f'id="{dom_id}"') < sec_close, \
            f"the secondary reading mount #{dom_id} left the disclosure"


def test_the_page_markup_is_balanced_and_served_shape():
    """The page must parse cleanly and stay under the server's 2MB serve cap
    (tools/live_dashboard.py refuses larger documents), so authoring mistakes
    fail here instead of in the coordinator's browser pass.
    """
    from html.parser import HTMLParser

    void = {"meta", "br", "hr", "input", "link", "img", "source", "wbr"}
    counts: dict[str, int] = {}

    class Balance(HTMLParser):
        def handle_starttag(self, tag, attrs):
            counts[tag] = counts.get(tag, 0) + 1

        def handle_endtag(self, tag):
            counts[tag] = counts.get(tag, 0) - 1

    bal = Balance()
    bal.feed(PAGE.read_text(encoding="utf-8"))
    bal.close()
    for tag, n in sorted(counts.items()):
        assert tag in void or n == 0, f"unbalanced <{tag}> markup ({n} unclosed)"
    assert PAGE.stat().st_size < 2_000_000, "page exceeds the server's 2MB serve cap"
