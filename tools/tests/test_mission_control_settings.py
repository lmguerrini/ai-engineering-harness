"""Mission Control Settings appearance regression controls.

Focused Node controls (driven through the resolved Node executable via a
subprocess helper, exactly like ``test_mission_control_ui.py``) for the appearance
surface covered here:

* preference allowlists: every new choice is allowlisted, every previously persisted
  value and default still validates, unknown/injected keys and non-allowlisted values
  are dropped, and values merely INHERITED from a stored object's prototype chain are
  never trusted;
* malformed storage payloads (truncated JSON, arrays, primitives, ``__proto__`` keys)
  always fall back to the frozen defaults;
* the exported compact timestamp ``MCDomain.compactTime`` and the exact
  ``MCDomain.formatTime`` (tooltip) render the SAME instant in the resolved zone,
  including the ``System`` selector, and never fabricate a moment from undateable input;
* ``MCComponents.appearanceSettings(ctx)`` — the frozen cross-worker Settings entry
  point — renders the complete page with the existing pref/reset hooks, the live
  preview marked as static presentation data, and no untrusted interpolation;
* the density × spacing token ownership: no rule keyed on ``data-density`` declares
  ``--gap`` in any layer, every spacing preset states its own explicit ``--gap``, and
  all nine density × spacing pairs resolve through the written cascade (tokens.css is
  parsed and the custom properties resolved per attribute combination — no expected
  value is baked into the reading logic) to nine distinct ``(pad, gap)`` combinations
  with the default pair exactly as before, independent of rule order;
* the responsive default at each measured viewport width: the resolver evaluates the
  real sheet — ``@media`` blocks included, their written ``max-width``/``min-width``
  conditions deciding which ones apply — so the narrow bands keep the tighter default
  rhythm they restate while the explicit tight/relaxed gaps and compact/spacious pads
  never move at any width, and the nine pairs stay distinct at every width.

Browser-level behaviour (computed tokens, real layout, real OS zone) is re-executed by
the coordinator in Chromium/WebKit; nothing here fakes a PASS.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from node_runtime import node_executable

HERE = pathlib.Path(__file__).resolve().parent
MC = HERE.parent / "mission_control"

DOMAIN = (MC / "domain.js").read_text(encoding="utf-8")
COMPONENTS = (MC / "components.js").read_text(encoding="utf-8")
APP = (MC / "app.js").read_text(encoding="utf-8")
TOKENS = (MC / "tokens.css").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def node():
    def run(script: str, *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [node_executable(), "-e", script],
            capture_output=True,
            text=True,
            timeout=120,
            env={**os.environ, **(env or {})},
        )

    return run


def node_domain(expr: str) -> str:
    """Node fragment that loads the REAL domain (and components) and evaluates expr."""
    return (
        f"const path=require('path');"
        f"require({json.dumps((MC / 'domain.js').as_posix())});"
        f"require({json.dumps((MC / 'fixture.js').as_posix())});"
        f"require({json.dumps((MC / 'components.js').as_posix())});"
        f"const D=globalThis.MCDomain,C=globalThis.MCComponents;"
        f"console.log('RESULT::'+JSON.stringify({expr}));"
    )


# --------------------------------------------------------------------------- static checks


@pytest.mark.parametrize("module", ["domain.js", "components.js", "app.js"])
def test_edited_modules_parse(module: str) -> None:
    """Each edited module must parse under Node."""
    proc = subprocess.run(
        [node_executable(), "--check", (MC / module).as_posix()],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, (module, proc.stderr[-2000:])


def test_pref_allowlist_gains_exactly_one_choice_per_dimension() -> None:
    """Three meaningful choices per dimension; motion keeps exactly its two distinct
    choices (system follows the OS setting, reduce always disables — a separate 'off'
    would be inert); rail stays expanded/collapsed only."""
    expected = {
        "tone": ["black", "graphite", "soft"],
        "type": ["small", "standard", "large"],
        "density": ["compact", "comfortable", "spacious"],
        "spacing": ["tight", "standard", "relaxed"],
        "graphs": ["compact", "balanced", "full"],
        "motion": ["system", "reduce"],
        "tz": ["System", "Europe/Rome", "UTC"],
        "rail": ["expanded", "collapsed"],
    }
    proc = subprocess.run(
        [node_executable(), "-e", node_domain("D.PREF_KEYS")],
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    match = re.search(r"RESULT::(.*)", proc.stdout, re.S)
    assert match, proc.stdout + proc.stderr
    assert json.loads(match.group(1)) == expected


def test_previous_defaults_and_values_survive() -> None:
    """Frozen defaults: an existing stored preference keeps validating identically, and
    a legacy stored motion 'off' (no longer a distinct choice) safely defaults."""
    proc = subprocess.run(
        [node_executable(), "-e", node_domain(
            "{defaults:D.validatePrefs(null),"
            "oldPersisted:D.validatePrefs({tone:'graphite',type:'large',density:'compact',"
            "spacing:'relaxed',graphs:'compact',motion:'reduce',tz:'UTC',rail:'collapsed'}),"
            "newChoices:D.validatePrefs({tone:'soft',type:'small',density:'spacious',"
            "spacing:'tight',graphs:'balanced',motion:'system',tz:'System',rail:'expanded'}),"
            "legacyOff:D.validatePrefs({motion:'off'})}"
        )],
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr[-2000]
    out = json.loads(re.search(r"RESULT::(.*)", proc.stdout, re.S).group(1))
    assert out["defaults"] == {
        "tone": "black", "type": "standard", "density": "comfortable", "spacing": "standard",
        "graphs": "full", "motion": "system", "tz": "System", "rail": "expanded",
    }, "the frozen preference defaults must not move"
    assert out["oldPersisted"]["tone"] == "graphite" and out["oldPersisted"]["tz"] == "UTC"
    assert out["oldPersisted"]["rail"] == "collapsed"
    assert out["newChoices"] == {
        "tone": "soft", "type": "small", "density": "spacious", "spacing": "tight",
        "graphs": "balanced", "motion": "system", "tz": "System", "rail": "expanded",
    }, "every advertised choice validates"
    assert out["legacyOff"] == {
        "tone": "black", "type": "standard", "density": "comfortable", "spacing": "standard",
        "graphs": "full", "motion": "system", "tz": "System", "rail": "expanded",
    }, "a stored legacy motion 'off' safely defaults to system"


def test_unknown_injected_and_nonallowlisted_values_are_dropped() -> None:
    proc = subprocess.run(
        [node_executable(), "-e", node_domain(
            "D.validatePrefs({tone:'DROP TABLE',tz:'<script>',mode:'demo',"
            "authority:'worker',graphs:'zoom',motion:'never',rail:'auto',bogus:'x'})"
        )],
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr[-2000]
    out = json.loads(re.search(r"RESULT::(.*)", proc.stdout, re.S).group(1))
    assert out == {
        "tone": "black", "type": "standard", "density": "comfortable", "spacing": "standard",
        "graphs": "full", "motion": "system", "tz": "System", "rail": "expanded",
    }, "mode/authority/unknown keys and non-allowlisted values never survive"


def test_malformed_storage_payloads_fall_back_to_defaults(node) -> None:
    script = node_domain(
        "[D.validatePrefs('garbage'),D.validatePrefs(7),D.validatePrefs([1,2]),"
        "D.validatePrefs({tz:null,type:42}),D.validatePrefs(true)]"
    )
    proc = node(script)
    assert proc.returncode == 0, proc.stderr[-2000:]
    defaults = {
        "tone": "black", "type": "standard", "density": "comfortable", "spacing": "standard",
        "graphs": "full", "motion": "system", "tz": "System", "rail": "expanded",
    }
    for entry in json.loads(re.search(r"RESULT::(.*)", proc.stdout, re.S).group(1)):
        assert entry == defaults


def test_inherited_preferences_are_never_trusted(node) -> None:
    """A value that exists only on a prototype chain is not a stored preference."""
    script = (
        "const path=require('path');"
        f"require({json.dumps((MC / 'domain.js').as_posix())});"
        "const D=globalThis.MCDomain;"
        "const stored=Object.create({tone:'soft',tz:'UTC',rail:'collapsed'});"
        "stored.type='small';"  # own property only
        "const out=D.validatePrefs(stored);"
        "console.log('RESULT::'+JSON.stringify({inheritedTone:out.tone,inheritedTz:out.tz,"
        "inheritedRail:out.rail,ownType:out.type}));"
    )
    proc = node(script)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(re.search(r"RESULT::(.*)", proc.stdout, re.S).group(1))
    assert out == {"inheritedTone": "black", "inheritedTz": "System",
                   "inheritedRail": "expanded", "ownType": "small"}


def test_proto_key_payload_is_not_a_preference(node) -> None:
    """A parsed __proto__ key is dropped, and never pollutes Object.prototype."""
    script = (
        "const path=require('path');"
        f"require({json.dumps((MC / 'domain.js').as_posix())});"
        "const D=globalThis.MCDomain;"
        "const stored=JSON.parse('{\"__proto__\":{\"tone\":\"soft\"},\"tone\":\"graphite\"}');"
        "const out=D.validatePrefs(stored);"
        "console.log('RESULT::'+JSON.stringify({tone:out.tone,polluted:({}).tone||'none'}));"
    )
    proc = node(script)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(re.search(r"RESULT::(.*)", proc.stdout, re.S).group(1))
    assert out == {"tone": "graphite", "polluted": "none"}


# --------------------------------------------------------------------------- timestamps


@pytest.mark.parametrize("zone", ["UTC", "Europe/Rome", "Asia/Kolkata", "America/Los_Angeles", "Pacific/Chatham"])
def test_compact_time_renders_the_same_instant_in_the_resolved_zone(node, zone: str) -> None:
    script = node_domain(
        "{utc:D.compactTime('2026-10-22T10:00:00+00:00','UTC'),"
        "rome:D.compactTime('2026-10-22T10:00:00+00:00','Europe/Rome'),"
        "system:D.compactTime('2026-10-22T10:00:00+00:00','System'),"
        "systemResolved:D.compactTime('2026-10-22T10:00:00+00:00',D.systemTimeZone()),"
        "exactUtc:D.formatTime('2026-10-22T10:00:00+00:00','UTC'),"
        "exactRome:D.formatTime('2026-10-22T10:00:00+00:00','Europe/Rome'),"
        "badZone:D.compactTime('2026-10-22T10:00:00+00:00','Mars/Olympus'),"
        "zoneName:D.systemTimeZone()}"
    )
    proc = node(script, env={"TZ": zone})
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(re.search(r"RESULT::(.*)", proc.stdout, re.S).group(1))
    assert re.fullmatch(r"\d{2} [A-Z][a-z]{2} \d{2}:\d{2}", out["utc"]), out
    # Rome is UTC+2 on the fixed sample day: same instant, different presentation only.
    assert out["utc"].split(" ")[2] != out["rome"].split(" ")[2], out
    assert out["utc"].replace("24:", "00:") == "22 Oct 10:00", out
    assert out["rome"].replace("24:", "00:") == "22 Oct 12:00", out
    # System presents the instant in the process's actual time zone.
    instant = datetime.fromisoformat("2026-10-22T10:00:00+00:00")
    expected_system_time = instant.astimezone(ZoneInfo(zone)).strftime("%H:%M")
    assert out["system"].endswith(expected_system_time), out
    # An unknown zone falls back to UTC, never to a crash or a fabricated moment.
    assert out["badZone"] == out["utc"], out
    # The exact (tooltip) form carries the zone label; compact drops presentation only.
    assert out["exactUtc"].endswith("UTC") and "2026" in out["exactUtc"], out
    assert out["exactRome"].endswith("Rome") and "2026" in out["exactRome"], out
    assert len(out["exactUtc"]) > len(out["utc"]), out
    assert re.fullmatch(r"[A-Za-z_]+(/[A-Za-z0-9_+-]+)+|UTC", out["zoneName"]), out


def test_compact_time_never_fabricates_a_moment(node) -> None:
    script = node_domain(
        "{empty:D.compactTime('', 'UTC'), null:D.compactTime(null,'UTC'),"
        "junk:D.compactTime('not-a-timestamp','Europe/Rome'),"
        "exactJunk:D.formatTime('not-a-timestamp','Europe/Rome')}"
    )
    proc = node(script)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(re.search(r"RESULT::(.*)", proc.stdout, re.S).group(1))
    assert out["empty"] == "—" and out["null"] == "—", out
    assert out["junk"] == "not-a-timestamp" and out["exactJunk"] == "not-a-timestamp", out


# --------------------------------------------------------------------------- settings page


def test_appearance_settings_renders_the_complete_page_with_frozen_hooks(node) -> None:
    script = (
        "const path=require('path');"
        f"require({json.dumps((MC / 'domain.js').as_posix())});"
        f"require({json.dumps((MC / 'fixture.js').as_posix())});"
        f"require({json.dumps((MC / 'components.js').as_posix())});"
        "const D=globalThis.MCDomain,C=globalThis.MCComponents;"
        "const html=C.appearanceSettings({snapshot:null,mode:'demo',"
        "prefs:D.validatePrefs(null),state:{}});"
        "const keys=[...html.matchAll(/data-pref=\"([a-z]+)\"/g)].map(m=>m[1]);"
        "console.log('RESULT::'+JSON.stringify({len:html.length,keys:[...new Set(keys)],"
        "hasReset:html.includes('data-action=\"reset-prefs\"'),"
        "hasTokenGrid:html.includes('id=\"token-grid\"'),"
        "hasPrefNote:html.includes('id=\"preference-note\"'),"
        "hasStorageState:html.includes('id=\"storage-state\"'),"
        "hasTzResolved:html.includes('id=\"tz-resolved\"'),"
        "hasPreview:html.includes('id=\"live-appearance-preview\"'),"
        "hasStaticMarker:html.includes('UI EXAMPLE / STATIC PRESENTATION DATA'),"
        "hasRailSample:html.includes('preview-rail'),"
        "hasMotionSample:html.includes('preview-hover-sample'),"
        "hasTimestamp:html.includes('2026-10-22T10:00:00+00:00'),"
        "hasPresets:html.includes('preset-card'),"
        "hasRing:html.includes('class=\"ring'),"
        "hasSegments:html.includes('segmented'),"
        "hasHistogram:html.includes('histogram'),"
        "hasSecondaryMarker:html.includes('secondary-chart'),"
        "hasPresetCompare:html.includes('preset-compare-cell'),"
        "compareCells:(html.match(/preset-compare-cell/g)||[]).length,"
        "sameListEverywhere:(html.match(/density follows the interface density preference/g)||[]).length,"
        "noMotionOffOption:!html.includes('value=\"off\"'),"
        "motionHumanLabels:html.includes('System — follow the OS')&&html.includes('On — always reduce'),"
        "toneHumanLabel:html.includes('Pure black'),"
        "noRedundantSamplePanel:!html.includes('Shared component system')&&!html.includes('component-sample')&&!html.includes('swatches'),"
        "noOffProse:!html.match(/reduce and off/),"
        "hasNoInlineScript:!html.includes('<script'),"
        "demoTag:html.includes('DEMO')}));"
    )
    proc = node(script)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(re.search(r"RESULT::(.*)", proc.stdout, re.S).group(1))
    assert out["len"] > 2000, "the settings page must be the complete surface"
    assert out["keys"] == ["tone", "type", "density", "spacing", "graphs", "motion", "tz", "rail"]
    for flag in ("hasReset", "hasTokenGrid", "hasPrefNote", "hasStorageState", "hasTzResolved",
                 "hasPreview", "hasStaticMarker", "hasRailSample", "hasMotionSample",
                 "hasTimestamp", "hasPresets", "hasRing", "hasSegments", "hasHistogram",
                 "hasSecondaryMarker", "hasPresetCompare",
                 "noMotionOffOption", "motionHumanLabels", "toneHumanLabel",
                 "noRedundantSamplePanel", "noOffProse",
                 "hasNoInlineScript", "demoTag"):
        assert out[flag] is True, (flag, out)
    # one compact comparison row per dimension: 3 density cells + 3 spacing cells, and the
    # SAME miniature list literal inside every one of them (7 = 1 preview list + 6 cells).
    assert out["compareCells"] == 6, out
    assert out["sameListEverywhere"] == 7, out


def test_appearance_settings_escapes_and_revalidates_prefs(node) -> None:
    script = (
        "const path=require('path');"
        f"require({json.dumps((MC / 'domain.js').as_posix())});"
        f"require({json.dumps((MC / 'components.js').as_posix())});"
        "const D=globalThis.MCDomain,C=globalThis.MCComponents;"
        "const hostile={tone:'DROP TABLE',type:'<script>',density:'compact',"
        "spacing:'tight',graphs:'balanced',motion:'off',tz:'System',rail:'collapsed',"
        "evil:'<script>alert(1)</script>'};"
        "const html=C.appearanceSettings({prefs:hostile,mode:'real',state:{}});"
        "const clean=D.validatePrefs(hostile);"
        "console.log('RESULT::'+JSON.stringify({noScript:!html.includes('<script'),"
        "toneSelected:html.includes('<option value=\"black\" selected'),"
        "validated:D.validatePrefs(hostile),"
        "railSelected:html.includes('<option value=\"collapsed\" selected'),"
        "typeStandard:html.includes('<option value=\"standard\" selected')}));"
    )
    proc = node(script)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(re.search(r"RESULT::(.*)", proc.stdout, re.S).group(1))
    assert out["noScript"] is True, "untrusted preference values never reach markup"
    assert out["toneSelected"] is True
    assert out["railSelected"] is True, "allowlisted values still preselect"
    assert out["typeStandard"] is True, "non-allowlisted type falls back to standard"
    assert out["validated"]["tone"] == "black" and out["validated"]["type"] == "standard"
    # motion 'off' is no longer an allowlisted choice: hostile or legacy, it defaults.
    assert out["validated"]["motion"] == "system"


def test_app_writes_root_and_body_attributes_with_allowlisted_values() -> None:
    """The root-cause fix: CSS keys off html[data-*]; body keeps the mirrored copy."""
    assert re.search(r"root\.dataset\[k\]\s*=\s*values\[k\];\s*b\.dataset\[k\]\s*=\s*values\[k\]", APP)
    assert re.search(r"root\.dataset\.rail\s*=\s*prefs\.rail", APP)
    assert re.search(r"root\.dataset\.sidebar\s*=\s*prefs\.rail", APP)
    assert "updateAppearanceReadout" in APP and "readComputedTokens" in APP
    assert "getComputedStyle" in APP, "token readout reads computed CSS, not a token table"
    # The readout builds DOM nodes and writes textContent only — no markup assembly.
    start = APP.index("function readComputedTokens")
    end = APP.index("/* --- routing", start)
    region = APP[start:end]
    assert "createElement" in region and "textContent" in region, region[-800:]
    assert "innerHTML" not in region and "insertAdjacentHTML" not in region, region[-800:]


def test_css_covers_every_advertised_choice_on_the_root() -> None:
    rules = re.sub(r"/\*.*?\*/", "", TOKENS, flags=re.S)  # comments out; code only
    for selector in (
        "html[data-tone=graphite]", "html[data-tone=soft]",
        "html[data-type=small]", "html[data-type=large]",
        "html[data-density=compact]", "html[data-density=spacious]",
        "html[data-spacing=tight]", "html[data-spacing=standard]",
        "html[data-spacing=relaxed]",
        "html[data-graphs=compact]", "html[data-graphs=balanced]",
        "html[data-motion=reduce]",
        "html[data-rail=collapsed]", "html[data-sidebar=collapsed]",
    ):
        assert selector in TOKENS, f"missing appearance selector {selector}"
    # motion has exactly two meaningful choices: the redundant 'off' rule is gone and the
    # OS accessibility media rule stays untouched.
    assert "html[data-motion=off]" not in TOKENS, "no inert third motion preset may ship"
    assert "@media(prefers-reduced-motion:reduce)" in TOKENS, "the OS reduced-motion rule must stay"
    assert not re.search(r"(^|[;{\s])zoom\s*:", rules), "no zoom hack may scale the UI"
    assert not re.search(r"transform\s*:\s*scale\s*\(", rules), \
        "font scale must not be a transform scaling hack"
    assert "preview-canvas" in TOKENS and "preset-card" in TOKENS
    assert rules.count("var(--scale)") > 100, \
        "the fixed-px text roles must be scale-aware"
    # Graph density may only hide the secondary detail marker.
    hidden = re.findall(r"html\[data-graphs=[a-z]+\][^{}]*\{[^{}]*display:none[^{}]*\}", TOKENS)
    assert hidden and all("secondary-chart" in h for h in hidden), hidden


# --------------------------------------------------------------------------- density × spacing cascade

DENSITIES = ("compact", "comfortable", "spacious")
SPACINGS = ("tight", "standard", "relaxed")
# The remaining attribute values app.js writes on the root element for the default
# appearance; only density/spacing vary below, exactly like the page's two selects.
ROOT_ATTRIBUTES = {
    "tone": "black", "type": "standard", "graphs": "full",
    "motion": "system", "rail": "expanded", "sidebar": "expanded",
}
# The collision-free matrix this sheet must produce; the resolver below reads the real
# values out of tokens.css, this pin is what the cascade must keep landing on.
EXPECTED_TABLE = {
    ("compact", "tight"): {"--pad": "14px", "--gap": "10px"},
    ("compact", "standard"): {"--pad": "14px", "--gap": "14px"},
    ("compact", "relaxed"): {"--pad": "14px", "--gap": "19px"},
    ("comfortable", "tight"): {"--pad": "18px", "--gap": "10px"},
    ("comfortable", "standard"): {"--pad": "18px", "--gap": "14px"},
    ("comfortable", "relaxed"): {"--pad": "18px", "--gap": "19px"},
    ("spacious", "tight"): {"--pad": "22px", "--gap": "10px"},
    ("spacious", "standard"): {"--pad": "22px", "--gap": "14px"},
    ("spacious", "relaxed"): {"--pad": "22px", "--gap": "19px"},
}
# The same matrix at each measured viewport width. The narrow bands move ONLY the
# default pair: comfortable follows the :root restatement and standard the spacing
# restatement inside the very same block, while every explicit preset (the compact and
# spacious pads, the tight and relaxed gaps) keeps its desktop value at every width.
VIEWPORT_WIDTHS = (1440, 1000, 390)
PAD_AT_WIDTH = {
    1440: {"compact": "14px", "comfortable": "18px", "spacious": "22px"},
    1000: {"compact": "14px", "comfortable": "15px", "spacious": "22px"},
    390: {"compact": "14px", "comfortable": "17px", "spacious": "22px"},
}
GAP_AT_WIDTH = {
    1440: {"tight": "10px", "standard": "14px", "relaxed": "19px"},
    1000: {"tight": "10px", "standard": "11px", "relaxed": "19px"},
    390: {"tight": "10px", "standard": "13px", "relaxed": "19px"},
}
EXPECTED_TABLES = {
    width: {(d, s): {"--pad": PAD_AT_WIDTH[width][d], "--gap": GAP_AT_WIDTH[width][s]}
            for d in DENSITIES for s in SPACINGS}
    for width in VIEWPORT_WIDTHS
}


def _rules_outside_media(css: str) -> list[tuple[str, str]]:
    """(selector text, declarations) for every simple rule outside @media blocks.

    The frozen responsive blocks restate --pad/--gap for narrow viewports only; the
    density × spacing matrix is the base cascade, so media blocks are excluded exactly
    the way a default-width viewport excludes them."""
    no_comments = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    no_media = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", no_comments)
    return [(m.group(1), m.group(2)) for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", no_media)]


def _media_rules(css: str) -> list[tuple[str | None, str, str]]:
    """(media condition or None for the base layer, selector text, declarations) for every
    simple rule in the sheet, one @media level deep, in document order. The written sheet
    keeps every rule flat and every @media body free of nesting, so brace counting here is
    exact; a selector that still carries @media would mean a block the scan mis-handled."""
    no_comments = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules: list[tuple[str | None, str, str]] = []
    for m in re.finditer(
        r"@media([^{]*)\{((?:[^{}]*\{[^{}]*\})*[^{}]*)\}|([^{}]+)\{([^{}]*)\}", no_comments
    ):
        if m.group(1) is not None:
            inner = re.findall(r"([^{}]+)\{([^{}]*)\}", m.group(2))
            assert inner, f"@media block with no rules must not exist: {m.group(0)[:120]}"
            rules.extend((m.group(1), sels, decls) for sels, decls in inner)
        else:
            assert "@media" not in m.group(3), m.group(0)[:120]
            rules.append((None, m.group(3), m.group(4)))
    return rules


def _media_applies_at_width(condition: str, width: int) -> bool | None:
    """Evaluate a WRITTEN media condition at a viewport width. True/False when every
    feature in it is a width feature, else None — a height, print or motion-preference
    condition cannot be decided from a width alone (that verdict never depends on the
    width passed in)."""
    features = re.findall(r"\(([^)]*)\)", condition)
    if not features:
        return None
    applies = True
    for feature in features:
        m = re.fullmatch(r"\s*(max-width|min-width)\s*:\s*([\d.]+)px\s*", feature)
        if not m:
            return None
        bound = float(m.group(2))
        applies = applies and (width <= bound if m.group(1) == "max-width" else width >= bound)
    return applies


def _matching_root_specs(selector_text: str, attrs: dict) -> list[tuple[int, int, int]]:
    """Specificities of the selectors in a list that match the root element carrying
    `attrs`. Only whole-element selectors count (:root or html[data-…] compounds, no
    combinators): html[data-density=compact] .setting-row targets a descendant and
    never writes the root's own custom properties."""
    specs: list[tuple[int, int, int]] = []
    for sel in selector_text.split(","):
        s = sel.strip()
        if s == ":root":
            specs.append((0, 1, 0))  # (ids, classes/attributes/pseudo-classes, types)
            continue
        if not re.fullmatch(r"html(?:\[[^\]]+\])+", s):
            continue
        pairs = re.findall(r"\[data-([a-z]+)=([a-z]+)\]", s)
        if pairs and all(attrs.get(a) == v for a, v in pairs):
            specs.append((0, len(pairs), 1))
    return specs


def _resolve_root_tokens(
    css: str, density: str, spacing: str, *, reverse_order: bool = False, width: int | None = None
) -> dict:
    """Resolve --pad/--gap on the root element the way the written cascade does: the
    matching declaration with the highest specificity wins, ties break by source order.
    width=None reads the base layer only (a viewport no written block covers); an integer
    width also folds in every @media block whose written condition holds there, in the
    same document order the browser layers them. No expected value is built in —
    everything comes from the parsed sheet."""
    attrs = dict(ROOT_ATTRIBUTES, density=density, spacing=spacing)
    if width is None:
        rules = _rules_outside_media(css)
    else:
        rules = [
            (sels, decls) for cond, sels, decls in _media_rules(css)
            if cond is None or _media_applies_at_width(cond, width)
        ]
    won: dict[str, tuple[tuple[int, int, int], int, str]] = {}
    for index, (sels, decls) in enumerate(rules):
        order = -index if reverse_order else index
        specs = _matching_root_specs(sels, attrs)
        if not specs:
            continue
        spec = max(specs)
        for chunk in decls.split(";"):
            prop, sep, value = chunk.partition(":")
            prop = prop.strip()
            if sep and prop in ("--pad", "--gap"):
                if prop not in won or won[prop][0:2] <= (spec, order):
                    won[prop] = (spec, order, value.strip())
    return {prop: value for prop, (_, _, value) in won.items()}


def _pair_table(css: str = TOKENS, *, reverse_order: bool = False, width: int | None = None) -> dict:
    return {
        (d, s): _resolve_root_tokens(css, d, s, reverse_order=reverse_order, width=width)
        for d in DENSITIES for s in SPACINGS
    }


def test_density_rules_never_declare_gap() -> None:
    """Ownership as written: no rule keyed on data-density — root-level or descendant,
    base layer or inside a responsive block — may declare --gap; the panel inset and the
    settings row rhythm stay its effects."""
    offenders = [
        (sel, decls) for sel, decls in _rules_outside_media(TOKENS)
        if "data-density" in sel and "--gap" in decls
    ] + [
        (sel, decls) for cond, sel, decls in _media_rules(TOKENS)
        if cond is not None and "data-density" in sel and "--gap" in decls
    ]
    assert not offenders, f"density must not write --gap: {offenders}"
    insets = {
        sel.strip(): decls for sel, decls in _rules_outside_media(TOKENS)
        if re.fullmatch(r"html\[data-density=(compact|spacious)\]", sel.strip())
    }
    assert set(insets) == {"html[data-density=compact]", "html[data-density=spacious]"}, insets
    assert all("--pad" in decls for decls in insets.values()), insets


def test_spacing_states_an_explicit_gap_for_every_preset() -> None:
    """All three spacing presets declare --gap themselves, so none can inherit a leaked
    density value; the scale is strict (tight < standard < relaxed) and standard keeps
    the root default so the default appearance is unchanged."""
    gaps: dict[str, str] = {}
    for spacing in SPACINGS:
        matches = [
            decls for sel, decls in _rules_outside_media(TOKENS)
            if sel.strip() == f"html[data-spacing={spacing}]"
        ]
        assert len(matches) == 1, f"spacing={spacing} needs exactly one root rule: {matches}"
        found = re.findall(r"--gap:([^;}]+)", matches[0])
        assert len(found) == 1, (spacing, found)
        gaps[spacing] = found[0].strip()
    assert len(set(gaps.values())) == 3, gaps
    root_rule = re.search(r":root\{[^}]*\}", re.sub(r"/\*.*?\*/", "", TOKENS, flags=re.S))
    default_gap = re.search(r"--gap:([^;}]+)", root_rule.group(0)).group(1).strip()
    assert gaps["standard"] == default_gap, "standard must keep the default rhythm"
    px = {k: int(v.split("px")[0]) for k, v in gaps.items()}
    assert px["tight"] < px["standard"] < px["relaxed"], gaps


def test_all_nine_density_spacing_pairs_resolve_independently() -> None:
    """The written cascade yields nine DISTINCT (pad, gap) combinations: within each
    density the three spacings give three distinct gaps, within each spacing the three
    densities give three distinct pads, and the default pair computes exactly as today
    (--pad:18px, --gap:14px)."""
    table = _pair_table()
    assert set(table) == set(EXPECTED_TABLE)
    assert all(v.get("--pad") and v.get("--gap") for v in table.values()), table
    assert len({(v["--pad"], v["--gap"]) for v in table.values()}) == 9, \
        "every density × spacing pair must be a distinct (pad, gap)"
    for d in DENSITIES:  # spacing alone moves the rhythm inside a density
        assert len({table[(d, s)]["--gap"] for s in SPACINGS}) == 3, (d, table)
        assert len({table[(d, s)]["--pad"] for s in SPACINGS}) == 1, (d, table)
    for s in SPACINGS:  # density alone moves the inset inside a spacing
        assert len({table[(d, s)]["--pad"] for d in DENSITIES}) == 3, (s, table)
        assert len({table[(d, s)]["--gap"] for d in DENSITIES}) == 1, (s, table)
    assert table[("comfortable", "standard")] == {"--pad": "18px", "--gap": "14px"}, \
        "the default appearance must compute exactly as before"
    assert table == EXPECTED_TABLE, table


def test_resolution_is_independent_of_rule_order() -> None:
    """Re-evaluating the same written rules with the OPPOSITE tie-break (earliest wins
    instead of latest) must land on the identical matrix: with exactly one writer per
    token, source order decides nothing. A --gap reintroduced on any density rule (equal
    specificity, position-dependent) breaks this immediately."""
    assert _pair_table(reverse_order=True) == _pair_table() == EXPECTED_TABLE


# ------------------------------------------------------- responsive width resolution


def test_wide_viewport_pin_is_the_desktop_pin() -> None:
    """The per-width pin table extends the desktop pin, never replaces it: the widest
    measured viewport resolves to exactly the base-layer matrix."""
    assert EXPECTED_TABLES[1440] == EXPECTED_TABLE


def test_media_conditions_decide_the_narrow_bands_not_a_constant() -> None:
    """The width resolver evaluates the written @media conditions themselves: the
    default pair flips exactly at the edges the sheet states — the 1100px band is
    inclusive on its upper bound, the 761px band inclusive on its lower bound — and a
    viewport one pixel past an edge keeps the previous reading. No block-to-width
    mapping is fixed in this file; only the parsed conditions decide."""
    desktop = _resolve_root_tokens(TOKENS, "comfortable", "standard")
    assert desktop == {"--pad": "18px", "--gap": "14px"}, desktop
    assert _pair_table(width=1101)[("comfortable", "standard")] == desktop
    for width in (1100, 761):  # the mid band holds on both of its written edges
        assert _pair_table(width=width)[("comfortable", "standard")] == \
            {"--pad": "15px", "--gap": "11px"}, width
    assert _pair_table(width=760)[("comfortable", "standard")] == \
        {"--pad": "17px", "--gap": "13px"}


@pytest.mark.parametrize("width", VIEWPORT_WIDTHS)
def test_nine_pairs_resolve_at_every_viewport_width(width: int) -> None:
    """At each measured width the real sheet — base layer plus every @media block whose
    written condition holds there — yields the responsive matrix: the default pair
    follows the narrow-band restatement while every explicit preset keeps its value,
    nine DISTINCT (pad, gap) combinations, three distinct gaps inside each density and
    three distinct pads inside each spacing."""
    table = _pair_table(width=width)
    assert table == EXPECTED_TABLES[width], width
    assert all(v.get("--pad") and v.get("--gap") for v in table.values()), (width, table)
    assert len({(v["--pad"], v["--gap"]) for v in table.values()}) == 9, \
        "every density × spacing pair must be a distinct (pad, gap)"
    for d in DENSITIES:  # spacing alone moves the rhythm inside a density
        assert len({table[(d, s)]["--gap"] for s in SPACINGS}) == 3, (width, d, table)
        assert len({table[(d, s)]["--pad"] for s in SPACINGS}) == 1, (width, d, table)
    for s in SPACINGS:  # density alone moves the inset inside a spacing
        assert len({table[(d, s)]["--pad"] for d in DENSITIES}) == 3, (width, s, table)
        assert len({table[(d, s)]["--gap"] for d in DENSITIES}) == 1, (width, s, table)


def test_root_pair_tokens_keep_single_writers_in_every_layer() -> None:
    """--gap is declared only where spacing owns it (a spacing preset rule, or the root
    default the standard preset follows) and --pad only where density owns it (a density
    preset rule, or the root default) — in the base layer and inside every responsive
    block alike, so no other selector can move the pair at any width."""
    for cond, sels, decls in _media_rules(TOKENS):
        for prop, keyed in (("--gap", "data-spacing"), ("--pad", "data-density")):
            if not re.search(prop + r"\s*:", decls):
                continue
            for sel in sels.split(","):
                s = sel.strip()
                assert s == ":root" or f"[{keyed}=" in s, (prop, cond, s)


def test_width_blind_blocks_never_write_the_root_pair() -> None:
    """A @media condition this resolver cannot decide from a width alone (a height
    floor, print, a motion preference) never declares the root pair, so folding only
    the width-decidable blocks into a viewport resolution still reads every declaration
    that can move --pad/--gap on the root."""
    attrs = dict(ROOT_ATTRIBUTES, density="comfortable", spacing="standard")
    for cond, sels, decls in _media_rules(TOKENS):
        if cond is None or _media_applies_at_width(cond, 1440) is not None:
            continue  # base layer or width-decidable; the None verdict is width-blind
        if not _matching_root_specs(sels, attrs):
            continue
        assert not re.search(r"--pad\s*:|--gap\s*:", decls), (cond, sels, decls)
