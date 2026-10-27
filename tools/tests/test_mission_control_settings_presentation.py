"""Mission Control Settings appearance and concise REAL presentation.

Focused Node controls (driven through the resolved Node executable via a
subprocess helper, exactly like ``test_mission_control_ui.py``) for the presentation
surface covered here — no fake DOM scaffolding, only the real browser modules
evaluated headless:

* compact timestamps on the Overview recent-activity list and the Activity timeline: the
  SAME source instant presented compactly in the selected display timezone, with the
  EXACT original source string (seconds/offset intact) preserved in the machine-readable
  ``datetime`` attribute and the hover/AT title, order untouched, and the demo fixture's
  bare clock values never fabricated into a moment;
* the REAL decision hero carries a structured blocker-kind/project heading only, with the
  full bounded source text inspectable in a collapsed native disclosure — no invented
  founder action;
* the Overview global heading is UNKNOWN with concise coverage when the snapshot
  population is PARTIAL, while complete populations keep the modal-state heading, the
  three-card lower layout, known-zero rendering, native-quota freshness and the
  local-Git missing-remote semantics stay exactly as before, and critical refusals stay
  visible inside the existing Data Health disclosure;
* the motion preference exposes exactly its two meaningful choices (system follows the OS
  setting, reduce always disables), no inert 'off' preset ships in CSS or markup, and the
  OS reduced-motion rule is never weakened;
* Settings presentation samples are all inside the marked UI EXAMPLE / STATIC
  PRESENTATION DATA surface, the removed 18/36 sample ring cannot read as REAL mission
  completion, and the compact density/spacing comparison rides the shared preview-list
  primitives with each cell scoping exactly the one custom property its dimension's
  root rules own — density cells the --pad inset, spacing cells the --gap rhythm —
  with the literals mirroring the values read back from tokens.css.

Browser-level behaviour (computed tokens, real layout, real OS zone) is re-executed by
the coordinator in Chromium/WebKit; nothing here fakes a PASS.
"""

from __future__ import annotations

import json
import pathlib
import re
import subprocess

import pytest

from node_runtime import node_executable

HERE = pathlib.Path(__file__).resolve().parent
MC = HERE.parent / "mission_control"

DOMAIN = (MC / "domain.js").read_text(encoding="utf-8")
COMPONENTS = (MC / "components.js").read_text(encoding="utf-8")
TOKENS = (MC / "tokens.css").read_text(encoding="utf-8")

PRELUDE = (
    "const path=require('path');"
    f"require({json.dumps((MC / 'domain.js').as_posix())});"
    f"require({json.dumps((MC / 'fixture.js').as_posix())});"
    f"require({json.dumps((MC / 'components.js').as_posix())});"
    f"require({json.dumps((MC / 'pages.js').as_posix())});"
    "const D=globalThis.MCDomain,C=globalThis.MCComponents,P=globalThis.MCPages;"
    "const NOW=Date.parse('2026-10-22T10:00:00+00:00');"
    # Minimal REAL snapshot builders, shaped exactly like the adversarial oracle's own
    # helpers: only what the assertions below need, through the REAL validators.
    "function missionEnvelope(over){const t=(id,state,accepted)=>({id,title:id,state,"
    "accepted:!!accepted,execution:{completed:1,required:2},workers:[],reviews:[],gates:[],dependencies:[]});"
    "return Object.assign({availability:'AVAILABLE',reason:null,schema:'rp-mission-1',"
    "scope:'UI finish',population_id:'ns-a',complete:true,declared_tasks:4,"
    "observed_at:'2026-10-22T09:00:00+00:00',freshness:'FRESH',age_seconds:600,"
    "classification:'private',capabilities:["
    "{id:'C1',title:'First',dependencies:[],tasks:[t('T1','verified',true),t('T2','completed',true)]},"
    "{id:'C2',title:'Second',dependencies:['C1'],tasks:[t('T3','running',false),t('T4','queued',false)]}],"
    "eta:null},over||{});}"
    "function projectRow(id,over){return Object.assign({id,name:'Project '+id,tier:'active',"
    "state:'ACTIONABLE_WORK_READY',state_reason:'declared work is ready',capability:'C1',"
    "next_action:'continue',source_updated_at:'2026-10-22T09:00:00+00:00',freshness:'FRESH',"
    "age_seconds:600,progress:{completed:2,required:4,label:'overview stages'},eta:null,"
    "elapsed_seconds:3600,work:{active:9,queued:2,blocked:0,completed:1},"
    "workers:{availability:'AVAILABLE',rows:[],counts:{running:3,queued:1,blocked:0,completed:1,paused:0,waiting:0,unknown:0}},"
    "blockers:[],tasks:[],events:[],verification:[],resources:[],warnings:[],"
    "mission:missionEnvelope(),git:null},over||{});}"
    "function snapshotBody(projects,over){return Object.assign({"
    "schema:'rp-live-dashboard-1',observed_at:'2026-10-22T10:00:00+00:00',revision:'rev-1',"
    "warnings:[],projects:projects||[projectRow('p1')]},over||{});}"
    "const ctxFor=(snap,tz)=>({snapshot:snap,mode:'real',prefs:D.validatePrefs(tz?{tz:tz}:null),"
    "state:{gitScope:'all',query:''},project:snap?snap.projects[0]:null});"
)


@pytest.fixture(scope="module")
def node():
    def run(script: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [node_executable(), "-e", PRELUDE + script],
            capture_output=True,
            text=True,
            timeout=120,
        )

    return run


def result_of(proc: subprocess.CompletedProcess) -> dict:
    assert proc.returncode == 0, proc.stderr[-3000:]
    match = re.search(r"RESULT::(.*)", proc.stdout, re.S)
    assert match, proc.stdout[-3000:] + proc.stderr[-3000:]
    return json.loads(match.group(1))


def result_true(proc: subprocess.CompletedProcess, flag: str) -> None:
    out = result_of(proc)
    assert out[flag] is True, (flag, out)


# --------------------------------------------------------------------------- timestamps


def test_compact_timestamps_preserve_exact_source_moments(node) -> None:
    """Overview + Activity render compactly in the selected zone with the exact original
    ISO (seconds/offset intact) in datetime/title; order untouched; same instant."""
    script = (
        "const events=["
        "{at:'2026-10-22T09:07:33+00:00',kind:'check',text:'first declared event text'},"
        "{at:'2026-10-22T08:44:05+00:00',kind:'review',text:'second declared event text'},"
        "{at:'2026-10-21T17:12:59+00:00',kind:'worker',text:'third declared event text'}];"
        "const snap=D.validateSnapshot(snapshotBody([projectRow('p1',{events:events})]),NOW).snapshot;"
        "const ov=P.overview(ctxFor(snap,'Europe/Rome'));"
        "const ac=P.activity(ctxFor(snap,'Europe/Rome'));"
        "const acUtc=P.activity(ctxFor(snap,'UTC'));"
        "const iso='2026-10-22T09:07:33+00:00';"
        "console.log('RESULT::'+JSON.stringify({"
        "ovDatetime:ov.includes('datetime=\"'+iso+'\"'),"
        "acDatetime:ac.includes('datetime=\"'+iso+'\"'),"
        "ovTitleExact:ov.includes('title=\"'+iso+' · '),"
        "acTitleExact:ac.includes('title=\"'+iso+' · '),"
        "ovCompact:ov.includes('>'+D.compactTime(iso,'Europe/Rome')+'<'),"
        "acCompact:ac.includes('>'+D.compactTime(iso,'Europe/Rome')+'<'),"
        "acCompactUtc:acUtc.includes('>'+D.compactTime(iso,'UTC')+'<'),"
        "sameInstantDifferentPresentation:D.compactTime(iso,'Europe/Rome').split(' ')[2]!==D.compactTime(iso,'UTC').split(' ')[2],"
        "compactIsShorter:D.compactTime(iso,'Europe/Rome').length<D.formatTime(iso,'Europe/Rome').length,"
        "orderPreserved:(()=>{const c=events.map(e=>D.compactTime(e.at,'Europe/Rome'));"
        "const i=c.map(s=>ac.indexOf(s));"
        "return i.every(x=>x>-1)&&i[0]<i[1]&&i[1]<i[2];})(),"
        "fullTextInTitle:ov.includes('title=\"first declared event text\"')&&ac.includes('title=\"first declared event text\"'),"
        "contextSeparate:ov.includes('<small>Project p1 · check</small>'),"
        "noLongFormAsBody:!ac.includes('>'+D.formatTime(iso,'Europe/Rome')+'<')}));"
    )
    out = result_of(node(script))
    for flag in ("ovDatetime", "acDatetime", "ovTitleExact", "acTitleExact", "ovCompact",
                 "acCompact", "acCompactUtc", "sameInstantDifferentPresentation",
                 "compactIsShorter", "orderPreserved", "fullTextInTitle",
                 "contextSeparate", "noLongFormAsBody"):
        assert out[flag] is True, (flag, out)


def test_default_timezone_resolves_system_and_never_rewrites_source_moments(node) -> None:
    """Unpersisted preferences display in the host's zone: the compact text follows
    that zone while the machine-readable attribute keeps the exact source string —
    the zone is presentation, never a rewrite of the moment."""
    script = (
        "const events=[{at:'2026-10-22T09:07:33+00:00',kind:'check',text:'default zone event text'}];"
        "const snap=D.validateSnapshot(snapshotBody([projectRow('p1',{events:events})]),NOW).snapshot;"
        "const prefs=D.validatePrefs(null);"
        "const ac=P.activity(ctxFor(snap,null));"
        "const iso='2026-10-22T09:07:33+00:00';"
        "console.log('RESULT::'+JSON.stringify({"
        "defaultIsSystem:prefs.tz==='System'&&D.PREF_DEFAULTS.tz==='System',"
        "resolvedIsHostZone:D.resolveZone(prefs.tz)===D.systemTimeZone(),"
        "compactInDefaultZone:ac.includes('>'+D.compactTime(iso,prefs.tz)+'<'),"
        "sourceStringUntouched:ac.includes('datetime=\"'+iso+'\"')}));"
    )
    out = result_of(node(script))
    for flag in ("defaultIsSystem", "resolvedIsHostZone", "compactInDefaultZone",
                 "sourceStringUntouched"):
        assert out[flag] is True, (flag, out)


def test_capacity_panel_siblings_and_historical_hatch_stays_on_track(node) -> None:
    script = (
        "const project=projectRow('p1',{resources:[{pool_id:'pool-a',kind:'rolling',window:'week',"
        "window_name:'Weekly',native_remaining:12,native_limit:40,native_unit:'requests',"
        "freshness:'STALE',observed_at:'2026-10-20T09:00:00+00:00'}]});"
        "const snap=D.validateSnapshot(snapshotBody([project]),NOW).snapshot;"
        "const html=P.capacity(ctxFor(snap,'UTC'));"
        "const vocab=html.indexOf('aria-label=\"Route vocabulary\"');"
        "const worker=html.indexOf('Declared worker readings');"
        "const vocabClose=html.indexOf('</section>',vocab);"
        "const card=html.match(/<div class=\"window historical-window\">([\\s\\S]*?)<\\/div>/);"
        "console.log('RESULT::'+JSON.stringify({"
        "workerAfterVocabulary:vocab>=0&&vocabClose>vocab&&worker>vocabClose,"
        "historicalTextPresent:html.includes('Historical reading · not current capacity'),"
        "historicalTrack:html.includes('unknown-track historical-track'),"
        "cardHasNoHatch:!!card&&!/class=\"[^\"]*hatched|background:\\s*var\\(--hatch\\)/.test(card[0])}));"
    )
    out = result_of(node(script))
    for flag in ("workerAfterVocabulary", "historicalTextPresent", "historicalTrack", "cardHasNoHatch"):
        assert out[flag] is True, (flag, out)


def test_preview_charts_and_mini_events_have_shrinkable_tracks() -> None:
    assert re.search(r"\.preview-charts\s*\{[^}]*grid-template-columns:[^}]*minmax\(0", TOKENS)
    assert re.search(r"\.mini-event\s*\{[^}]*grid-template-columns:[^}]*minmax\(0", TOKENS)
    assert re.search(r"\.mini-event\s*\{[^}]*min-width:\s*0", TOKENS)


def test_demo_clock_values_are_never_fabricated_into_moments(node) -> None:
    """The fixture's bare HH:MM clock values stay their raw bounded text with no
    machine datetime attribute; the compact form is honest about undateable input."""
    script = (
        "const snap=D.validateSnapshot(globalThis.MCFixture.snapshot(),NOW).snapshot;"
        "const ctx={snapshot:snap,mode:'demo',prefs:D.validatePrefs(null),state:{},project:snap.projects[0]};"
        "const ac=P.activity(ctx);const ov=P.overview(ctx);"
        "console.log('RESULT::'+JSON.stringify({"
        "rawClockShown:ac.includes('>14:32<'),"
        "noDatetimeOnUndateable:!/<time datetime=\"14:32\"/.test(ac),"
        "noDatetimeAnywhere:!/<time datetime=/.test(ac),"
        "demoLabelStillThere:ac.includes('synthetic'),"
        "overviewRawClock:ov.includes('>14:32<'),"
        "compactOfUndateable:D.compactTime('14:32','Europe/Rome')}));"
    )
    out = result_of(node(script))
    assert out["rawClockShown"] is True, out
    assert out["noDatetimeOnUndateable"] is True, out
    assert out["noDatetimeAnywhere"] is True, out
    assert out["demoLabelStillThere"] is True, out
    assert out["overviewRawClock"] is True, out
    assert out["compactOfUndateable"] == "14:32", out


def test_undateable_real_event_is_shown_verbatim_never_fabricated(node) -> None:
    """A REAL event whose declared moment does not parse stays its bounded raw text
    with no machine datetime attribute — in both compact and exact form."""
    script = (
        "const snap=D.validateSnapshot(snapshotBody([projectRow('p1',{events:["
        "{at:'not-a-timestamp',kind:'check',text:'undateable declared event'}]})]),NOW).snapshot;"
        "const ov=P.overview(ctxFor(snap,'Europe/Rome'));"
        "const ac=P.activity(ctxFor(snap,'Europe/Rome'));"
        "console.log('RESULT::'+JSON.stringify({"
        "verbatimShown:ov.includes('>not-a-timestamp<')&&ac.includes('>not-a-timestamp<'),"
        "noDatetime:!ov.includes('datetime=\"not-a-timestamp\"'),"
        "honestTitle:ov.includes('never fabricated'),"
        "exactFormMatches:D.formatTime('not-a-timestamp','Europe/Rome')==='not-a-timestamp'}));"
    )
    out = result_of(node(script))
    for flag in ("verbatimShown", "noDatetime", "honestTitle", "exactFormMatches"):
        assert out[flag] is True, (flag, out)


def test_disclosure_toggle_inside_routed_panel_does_not_navigate() -> None:
    """Toggling the hero's native disclosure must not also trigger the enclosing routed
    panel link: app.js returns to the native toggle first, while data-action controls
    still fall through."""
    app = (MC / "app.js").read_text(encoding="utf-8")
    assert "ev.target.closest('details')" in app
    suppression = re.search(
        r"const disclosure = ev\.target\.closest \? ev\.target\.closest\('details'\) : null;\s*"
        r"if \(disclosure && !\(ev\.target\.closest && ev\.target\.closest\('\[data-action\]'\)\)\) return;",
        app,
    )
    assert suppression, "the native disclosure toggle must be exempt from panel navigation"
    # the exemption runs BEFORE the routed-link branch
    click_region = app[app.index("document.addEventListener('click'"):app.index("case 'select-cap'")]
    assert click_region.index("closest('details')") < click_region.index("a[data-page]")


# --------------------------------------------------------------------------- decision hero


def test_real_decision_hero_is_structured_and_collapses_full_text(node) -> None:
    """Heading names the blocker KIND and project only; the full bounded source text
    stays inspectable verbatim in a collapsed native disclosure; no invented action."""
    detail = ("Founder sign-off required before the rewritten public lineage can be mapped "
              "onto the private history — the gate is declared by the owning continuation "
              "record and no approval exists in this UI.")
    script = (
        f"const detail={json.dumps(detail)};"
        "const snap=D.validateSnapshot(snapshotBody(["
        "projectRow('p1',{state:'BLOCKED_ON_HUMAN',state_reason:'waiting on founder',"
        "blockers:[{kind:'scope',detail:detail,blocks:['T9']}]}),"
        "projectRow('p2',{state:'BLOCKED_ON_HUMAN',state_reason:'waiting on founder',"
        "blockers:[{kind:'approval',detail:'second declared gate detail text',blocks:[]}]}),"
        "projectRow('p3')]),NOW).snapshot;"
        "const html=P.overview(ctxFor(snap,null));"
        "const hero=html.slice(html.indexOf('HUMAN GATES OBSERVED'),html.indexOf('HUMAN GATES OBSERVED')+2400);"
        "const h2=(hero.match(/<h2>([^<]*)<\\/h2>/)||[])[1]||'';"
        "console.log('RESULT::'+JSON.stringify({"
        "headingStructured:h2==='scope gate · Project p1',"
        "headingIsNotProse:!h2.includes('Founder sign-off'),"
        "fullTextCollapsed:hero.includes('<details class=\"hero-detail\">')&&hero.includes(detail),"
        "summaryLabelsInspection:hero.includes('declared gate'),"
        "escapedDetail:!hero.includes('<script'),"
        "noInventedAction:!hero.includes('Review options'),"
        "secondProjectStillListed:hero.includes('Also · Project p2'),"
        "inspectionChip:hero.includes('inspection only, no approval action exists')}));"
    )
    out = result_of(node(script))
    for flag in ("headingStructured", "headingIsNotProse", "fullTextCollapsed",
                 "summaryLabelsInspection", "escapedDetail", "noInventedAction",
                 "secondProjectStillListed", "inspectionChip"):
        assert out[flag] is True, (flag, out)


def test_real_decision_hero_state_reason_fallback(node) -> None:
    """No structured blocker row: the heading falls back to a structured gate label and
    the declared state reason stays inspectable — never silently dropped."""
    script = (
        "const snap=D.validateSnapshot(snapshotBody(["
        "projectRow('p1',{state:'BLOCKED_ON_HUMAN',state_reason:'continuation awaits a founder reply',blockers:[]})]),NOW).snapshot;"
        "const html=P.overview(ctxFor(snap,null));"
        "const hero=html.slice(html.indexOf('HUMAN GATES OBSERVED'),html.indexOf('HUMAN GATES OBSERVED')+2400);"
        "const h2=(hero.match(/<h2>([^<]*)<\\/h2>/)||[])[1]||'';"
        "console.log('RESULT::'+JSON.stringify({"
        "heading:h2,"
        "reasonKept:hero.includes('continuation awaits a founder reply'),"
        "collapsed:hero.includes('<details class=\"hero-detail\">')}));"
    )
    out = result_of(node(script))
    assert out["heading"] == "blocker gate · Project p1", out
    assert out["reasonKept"] is True and out["collapsed"] is True, out


def test_no_gate_declared_hero_is_unchanged(node) -> None:
    script = (
        "const snap=D.validateSnapshot(snapshotBody([projectRow('p1',{next_action:null})]),NOW).snapshot;"
        "const html=P.overview(ctxFor(snap,null));"
        "console.log('RESULT::'+JSON.stringify({"
        "zeroPending:html.includes('0 pending observed'),"
        "noAction:html.includes('No authorized next action is declared')}));"
    )
    out = result_of(node(script))
    assert out["zeroPending"] is True and out["noAction"] is True, out


# --------------------------------------------------------------------------- overview population


def test_overview_global_unknown_when_population_incomplete(node) -> None:
    """A PARTIAL project population (dropped malformed rows) yields the UNKNOWN global
    heading with concise coverage; a complete population keeps the modal state heading."""
    script = (
        "const partial=D.validateSnapshot(snapshotBody([projectRow('p1'),null]),NOW).snapshot;"
        "const complete=D.validateSnapshot(snapshotBody([projectRow('p1')]),NOW).snapshot;"
        "const hOf=(snap)=>{const h=P.overview(ctxFor(snap,null));"
        "const seg=h.slice(h.indexOf('GLOBAL ENGINEERING STATE'),h.indexOf('GLOBAL ENGINEERING STATE')+600);"
        "return (seg.match(/<h2>([^<]*)<\\/h2>/)||[])[1]||'';};"
        "const ovPartial=P.overview(ctxFor(partial,null));"
        "console.log('RESULT::'+JSON.stringify({"
        "partialHeading:hOf(partial),"
        "completeHeading:hOf(complete),"
        "coverageNote:ovPartial.includes('population incomplete: 1 unreadable row(s)'),"
        "subsetWording:ovPartial.includes('subset coverage only'),"
        "populationCompleteFlag:partial.populationComplete===false,"
        "droppedKept:partial.droppedProjects===1,"
        "recordsPreserved:partial.projects.length===1,"
        "missionRingRefused:ovPartial.includes('Mission acceptance unmeasured')}));"
    )
    out = result_of(node(script))
    assert out["partialHeading"] == "UNKNOWN", out
    assert out["completeHeading"] == "ACTIONABLE_WORK_READY", out
    for flag in ("coverageNote", "subsetWording", "populationCompleteFlag",
                 "droppedKept", "recordsPreserved", "missionRingRefused"):
        assert out[flag] is True, (flag, out)


def test_overview_incompleteness_precedes_no_projects_when_every_row_invalid(node) -> None:
    """A population whose EVERY raw row was dropped is PARTIAL, not a truly empty
    source: the global heading must stay UNKNOWN (incompleteness takes precedence
    over the no-projects reading), with dropped rows never counted as readings.
    Controls: the partial-with-survivors population keeps UNKNOWN and a genuinely
    empty COMPLETE source keeps NO PROJECTS OBSERVED — all via the REAL validator."""
    script = (
        "const dropped1=D.validateSnapshot(snapshotBody([null]),NOW).snapshot;"
        "const dropped2=D.validateSnapshot(snapshotBody([null,null]),NOW).snapshot;"
        "const partial=D.validateSnapshot(snapshotBody([projectRow('p1'),null]),NOW).snapshot;"
        "const completeEmpty=D.validateSnapshot(snapshotBody([]),NOW).snapshot;"
        "const hOf=(snap)=>{const h=P.overview(ctxFor(snap,null));"
        "const seg=h.slice(h.indexOf('GLOBAL ENGINEERING STATE'),h.indexOf('GLOBAL ENGINEERING STATE')+600);"
        "return (seg.match(/<h2>([^<]*)<\\/h2>/)||[])[1]||'';};"
        "const ovDropped1=P.overview(ctxFor(dropped1,null));"
        "const ovCompleteEmpty=P.overview(ctxFor(completeEmpty,null));"
        "console.log('RESULT::'+JSON.stringify({"
        "allInvalidHeading:hOf(dropped1),"
        "allInvalidTwoRowsHeading:hOf(dropped2),"
        "partialWithSurvivorHeading:hOf(partial),"
        "completeEmptyHeading:hOf(completeEmpty),"
        "rawDropped1Flags:dropped1.populationComplete===false&&dropped1.droppedProjects===1&&dropped1.projects.length===0,"
        "rawDropped2Flags:dropped2.populationComplete===false&&dropped2.droppedProjects===2&&dropped2.projects.length===0,"
        "rawCompleteEmptyFlags:completeEmpty.populationComplete===true&&completeEmpty.droppedProjects===0&&completeEmpty.projects.length===0,"
        "coverageNote:ovDropped1.includes('population incomplete: 1 unreadable row(s)'),"
        "subsetWording:ovDropped1.includes('subset coverage only'),"
        "noEmptySourceClaim:!ovDropped1.includes('NO PROJECTS OBSERVED'),"
        "malformedNotCounted:!ovDropped1.includes('1 registered project readings')&&ovDropped1.includes('0 registered project readings'),"
        "missionRingRefused:ovDropped1.includes('Mission acceptance unmeasured'),"
        "completeEmptyKeptEmpty:ovCompleteEmpty.includes('NO PROJECTS OBSERVED')&&!ovCompleteEmpty.includes('population incomplete')}));"
    )
    out = result_of(node(script))
    assert out["allInvalidHeading"] == "UNKNOWN", out
    assert out["allInvalidTwoRowsHeading"] == "UNKNOWN", out
    assert out["partialWithSurvivorHeading"] == "UNKNOWN", out
    assert out["completeEmptyHeading"] == "NO PROJECTS OBSERVED", out
    for flag in ("rawDropped1Flags", "rawDropped2Flags", "rawCompleteEmptyFlags",
                 "coverageNote", "subsetWording", "noEmptySourceClaim",
                 "malformedNotCounted", "missionRingRefused", "completeEmptyKeptEmpty"):
        assert out[flag] is True, (flag, out)


def test_overview_layout_and_semantics_unchanged(node) -> None:
    """Three-card lower layout, known-zero vs missing, native-quota freshness,
    local-Git missing-remote semantics, and visible critical refusals all stay."""
    script = (
        "const snap=D.validateSnapshot(snapshotBody(["
        "projectRow('p1',{work:{active:0,queued:0,blocked:0,completed:0},"
        "resources:[{pool_id:'pool-a',kind:'rate',window:'5h',window_name:'5h window',"
        "native_remaining:80,native_limit:100,native_unit:'requests',availability:'AVAILABLE',"
        "freshness:'FRESH',observed_at:'2026-10-22T09:00:00+00:00'}],"
        "git:{availability:'AVAILABLE',reason:null,observed_at:'2026-10-22T08:00:00+00:00',"
        "freshness:'FRESH',classification:'private',local:{daily:[{date:'2026-10-21',count:3}],"
        "total:3,last_commit:'x',branch:'main',head:'aaa'},remote:null,comparable:false}}),"
        "projectRow('p2',{work:{active:0,queued:0,blocked:0,completed:0},state:'UNKNOWN',"
        "state_reason:'the source reading was refused by its own source',warnings:['degraded evidence']})"
        "]),NOW).snapshot;"
        "const ov=P.overview(ctxFor(snap,null));"
        "console.log('RESULT::'+JSON.stringify({"
        "threeCards:(ov.match(/overview-lower/g)||[]).length>0&&ov.includes('Recent activity')&&ov.includes('Git &amp; GitHub')&&ov.includes('Provider capacity'),"
        "knownZeroRendered:ov.includes('0 running · 0 queued · 0 blocked'),"
        "quotaFreshness:ov.includes('FRESH')&&ov.includes('native remaining'),"
        "remoteNotObserved:ov.includes('remote not observed'),"
        "noFakeRemoteZero:!ov.includes('0 ahead'),"
        "healthDisclosure:ov.includes('Data Health —'),"
        "criticalVisible:ov.includes('critical authority/refusal')&&ov.includes('source refusal: the source reading was refused by its own source'),"
        "projectCount:ov.includes('2 registered project readings')}));"
    )
    out = result_of(node(script))
    for flag in ("threeCards", "knownZeroRendered", "quotaFreshness", "remoteNotObserved",
                 "noFakeRemoteZero", "healthDisclosure", "criticalVisible", "projectCount"):
        assert out[flag] is True, (flag, out)


def test_overview_scopes_work_and_keeps_project_names_primary(node) -> None:
    script = (
        "const partial=D.validateSnapshot(snapshotBody(["
        "projectRow('p1',{name:'Active & <One>',work:{active:0,queued:0,blocked:2,completed:0}}),"
        "projectRow('p2',{name:'No work',work:{active:null,queued:null,blocked:null,completed:null}}),"
        "projectRow('p3',{name:'Dropped row',work:{active:null,queued:null,blocked:null,completed:null}}) ,null]),NOW).snapshot;"
        "const ctx=ctxFor(partial,null);const ov=P.overview(ctx);"
        "const card=P.projectCard(ctx,partial.projects[0]);"
        "const project=P.project(ctx);"
        "console.log('RESULT::'+JSON.stringify({"
        "unknownGlobal:(ov.match(/<h2>([^<]*)<\\/h2>/)||[])[1]==='UNKNOWN',"
        "scopedCounts:ov.includes('0 running · 0 queued · 2 blocked — across 1 of 3 projects that report work'),"
        "unreportedNamed:ov.includes('work not reported: No work, Dropped row'),"
        "hostileProjectEscaped:ov.includes('Active &amp; &lt;One&gt;')&&!ov.includes('<One>'),"
        "projectNameHeading:card.includes('<h3>Active &amp; &lt;One&gt;</h3>'),"
        "capabilitySecondary:!card.includes('<h3>C1</h3>')&&card.includes('class=\\\"capability\\\" title=\\\"C1\\\"'),"
        "workspaceNamePrimary:project.includes('<h2>Active &amp; &lt;One&gt;</h2>'),"
        "workspaceCapabilitySecondary:project.includes('class=\\\"capability-secondary\\\" title=\\\"C1\\\"')}));"
    )
    out = result_of(node(script))
    for flag in ("unknownGlobal", "scopedCounts", "unreportedNamed", "hostileProjectEscaped",
                 "projectNameHeading", "capabilitySecondary", "workspaceNamePrimary",
                 "workspaceCapabilitySecondary"):
        assert out[flag] is True, (flag, out)


def test_decisions_render_each_blocker_with_full_escaped_text(node) -> None:
    details = [
        "First requirement is & <script>alert(1)</script>. Second sentence must remain in the disclosure.",
        "Second requirement cannot be skipped; the owning continuation records it.",
    ]
    script = (
        f"const first={json.dumps(details[0])};const second={json.dumps(details[1])};"
        "const snap=D.validateSnapshot(snapshotBody([projectRow('p1',{name:'A & <B>',"
        "state:'BLOCKED_ON_HUMAN',freshness:'STALE',source_updated_at:'2026-10-20T09:00:00+00:00',age_seconds:172800,next_action:null,blockers:["
        "{kind:'human',detail:first,blocks:['T1']},{kind:'human',detail:second,blocks:['T2']}]}),"
        "projectRow('p2',{next_action:'<img src=x onerror=1>'})]),NOW).snapshot;"
        "const ctx=ctxFor(snap,null);const html=P.decisions(ctx);const q=P.quality(ctx);const ov=P.overview(ctx);"
        "const titles=[...html.matchAll(/<h2>([^<]*)<\\/h2>/g)].map(x=>x[1]);"
        "console.log('RESULT::'+JSON.stringify({"
        "twoEntries:(html.match(/class=\\\"panel decision-card\\\"/g)||[]).length===2,"
        "readableKind:(html.match(/Human decision/g)||[]).length>=2,"
        "titleIsFirstSentence:titles[0]==='First requirement is &amp; &lt;script&gt;alert(1)&lt;/script&gt;.'&&titles[1].startsWith('Second requirement cannot be skipped'),"
        "titleNoEllipsis:titles.every(t=>!t.endsWith('…')&&!t.endsWith('...')) ,"
        "fullTextDisclosed:html.includes(first.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'))&&html.includes(second),"
        "shortDetailsOpen:html.includes('<details class=\\\"blocker-detail\\\" open>'),"
        "noAction:html.includes('No authorized next action is declared'),"
        "staleMarker:html.includes('data-verdict=\\\"STALE\\\"'),"
        "inspectGate:html.includes('Inspect declared gate'),"
        "firstUnblockedActionEscaped:ov.includes('&lt;img src=x onerror=1&gt;')&&!ov.includes('<img src=x onerror=1>'),"
        "qualityConcise: q.includes('First requirement is &amp; &lt;script&gt;alert(1)&lt;/script&gt;.'),"
        "escapedHostile:!html.includes('<script>alert(1)</script>')&&!q.includes('<script>alert(1)</script>')}));"
    )
    out = result_of(node(script))
    for flag in ("twoEntries", "readableKind", "titleIsFirstSentence", "titleNoEllipsis",
                 "fullTextDisclosed", "shortDetailsOpen", "noAction", "staleMarker",
                 "inspectGate", "firstUnblockedActionEscaped", "qualityConcise", "escapedHostile"):
        assert out[flag] is True, (flag, out)


def test_activity_uses_compact_help_and_full_title_attribute(node) -> None:
    full_title = "A long declared checkpoint title with & <markup> that must remain available in full."
    script = (
        f"const title={json.dumps(full_title)};"
        "const snap=D.validateSnapshot(snapshotBody([projectRow('p1',{events:[{at:'2026-10-22T09:41:27+00:00',"
        "kind:'checkpoint',text:title}]})]),NOW).snapshot;"
        "const html=P.activity(ctxFor(snap,'Europe/Rome'));"
        "console.log('RESULT::'+JSON.stringify({"
        "methodDetails:html.includes('<details class=\\\"timeline-method\\\"><summary>How this timeline is built</summary>'),"
        "eventFullTitle:html.includes('title=\\\"A long declared checkpoint title with &amp; &lt;markup&gt; that must remain available in full.\\\"'),"
        "compactTime:html.includes('datetime=\\\"2026-10-22T09:41:27+00:00\\\"'),"
        "fullWidthList:html.includes('class=\\\"panel activity-timeline\\\"'),"
        "noThroughputChart:!html.includes('histogram')}));"
    )
    out = result_of(node(script))
    for flag in ("methodDetails", "eventFullTitle", "compactTime", "fullWidthList", "noThroughputChart"):
        assert out[flag] is True, (flag, out)


# --------------------------------------------------------------------------- motion surface


def test_motion_has_exactly_two_meaningful_choices(node) -> None:
    script = (
        "console.log('RESULT::'+JSON.stringify({"
        "allowlist:D.PREF_KEYS.motion,"
        "reduceValidates:D.validatePrefs({motion:'reduce'}).motion==='reduce',"
        "systemValidates:D.validatePrefs({motion:'system'}).motion==='system',"
        "legacyOffDefaults:D.validatePrefs({motion:'off'}).motion==='system',"
        "neverDropped:D.validatePrefs({motion:'never'}).motion==='system'}));"
    )
    out = result_of(node(script))
    assert out["allowlist"] == ["system", "reduce"], out
    for flag in ("reduceValidates", "systemValidates", "legacyOffDefaults", "neverDropped"):
        assert out[flag] is True, (flag, out)


def test_css_keeps_os_rule_and_drops_inert_off() -> None:
    assert "html[data-motion=off]" not in TOKENS, "no inert third motion preset may ship"
    assert "html[data-motion=reduce]" in TOKENS
    reduce_rule = re.search(r"html\[data-motion=reduce\][^{}]*\{[^{}]*\}", TOKENS)
    assert reduce_rule, "the explicit reduce rule must stay"
    assert "animation:none" in reduce_rule.group(0).replace(" ", "")
    assert "transition:none" in reduce_rule.group(0).replace(" ", "")
    assert re.search(r"@media\(prefers-reduced-motion:reduce\)", TOKENS), \
        "the OS accessibility rule must never be weakened"
    assert "value=\"off\"" not in COMPONENTS, "no 'off' option may be advertised"


# --------------------------------------------------------------------------- Settings samples


def test_settings_samples_are_marked_and_cannot_read_as_real_completion(node) -> None:
    script = (
        "const html=C.appearanceSettings({snapshot:null,mode:'real',prefs:D.validatePrefs(null),state:{}});"
        "console.log('RESULT::'+JSON.stringify({"
        "staticMarker:html.includes('UI EXAMPLE / STATIC PRESENTATION DATA'),"
        "noSampleRingOf18of36:!html.includes('18 of 36'),"
        "noComponentSamplePanel:!html.includes('component-sample')&&!html.includes('Shared component system'),"
        "previewRingIsSample:html.includes('sample ring · 6 of 12 · static, not a reading'),"
        "computedTokensKept:html.includes('id=\"token-grid\"')&&html.includes('Computed global tokens'),"
        "accessibilityKept:html.includes('Accessibility')&&html.includes('interaction defaults'),"
        "motionCopyHasNoOff:!html.includes('reduce and off'),"
        "motionRowLabelled:html.includes('Reduced motion'),"
        "motionOptionsHuman:html.includes('System — follow the OS')&&html.includes('On — always reduce'),"
        "toneLabelsHuman:html.includes('Pure black')&&html.includes('Graphite')&&html.includes('Soft black'),"
        "storedValuesStrict:html.includes('value=\"black\"')&&html.includes('value=\"system\"')&&html.includes('value=\"reduce\"')}));"
    )
    out = result_of(node(script))
    for flag in ("staticMarker", "noSampleRingOf18of36", "noComponentSamplePanel",
                 "previewRingIsSample", "computedTokensKept", "accessibilityKept",
                 "motionCopyHasNoOff", "motionRowLabelled", "motionOptionsHuman",
                 "toneLabelsHuman", "storedValuesStrict"):
        assert out[flag] is True, (flag, out)


def test_preset_comparison_reuses_shared_primitives_and_token_literals(node) -> None:
    """Six comparison cells (3 density + 3 spacing) ride .preview-list primitives; each
    scopes exactly ONE token (--pad for the density cells, --gap for the spacing cells)
    and the SAME miniature list literal appears in every cell."""
    script = (
        "const html=C.appearanceSettings({snapshot:null,mode:'real',prefs:D.validatePrefs(null),state:{}});"
        "const cells=html.match(/<div class=\"preset-compare-cell\"[^>]*>/g)||[];"
        "console.log('RESULT::'+JSON.stringify({"
        "cellCount:cells.length,"
        "allUsePreviewList:(html.match(/preset-compare-cell/g)||[]).length>=6&&html.includes('preview-list-row'),"
        "densityScopes:cells.filter(c=>c.includes('--pad:')&&!c.includes('--gap:')).length,"
        "spacingScopes:cells.filter(c=>c.includes('--gap:')&&!c.includes('--pad:')).length,"
        "sameListEverywhere:(html.match(/density follows the interface density preference/g)||[]).length===7,"
        "onlyTokenOverrides:cells.every(c=>/^<div class=\"preset-compare-cell\" style=\"--(pad|gap):[0-9]+px\">$/.test(c))}));"
    )
    out = result_of(node(script))
    assert out["cellCount"] == 6, out
    assert out["densityScopes"] == 3 and out["spacingScopes"] == 3, out
    assert out["allUsePreviewList"] is True and out["sameListEverywhere"] is True, out
    assert out["onlyTokenOverrides"] is True, out


def test_settings_preview_grids_can_shrink_to_their_column() -> None:
    """The preview and its comparison rows must not impose intrinsic minimum widths."""
    css = TOKENS
    assert ".preview-canvas{display:grid;grid-template-columns:minmax(0,1fr)" in css
    assert ".preview-surface{display:grid;grid-template-columns:minmax(0,1fr)" in css
    assert ".preset-compare-row{grid-template-columns:repeat(2,minmax(0,1fr))}" in css
    assert ".preset-compare-row{grid-template-columns:minmax(0,1fr)}" in css
    assert ".preview-body{font-size:calc(13px * var(--scale));color:var(--ink);line-height:1.5;min-width:0;overflow-wrap:anywhere}" in css


def test_preset_comparison_cells_reference_the_same_tokens_the_root_rules_own(node) -> None:
    """Each RENDERED comparison cell references the same custom property its dimension's
    root rules declare, with the literal read back from the real tokens.css on disk —
    never a parallel sample set: density cells scope exactly the --pad the density rules
    (comfortable: the :root default) declare and never --gap; spacing cells scope exactly
    the --gap each of the three spacing rules declares and never --pad."""
    script = (
        "const fs=require('fs');"
        "const css=fs.readFileSync("
        + json.dumps((MC / "tokens.css").as_posix())
        + ",'utf8').replace(/\\/\\*[\\s\\S]*?\\*\\//g,'');"
        "const rule=(sel)=>{const m=css.match(new RegExp(sel.replace(/[.*+?^${}()|[\\]\\\\]/g,'\\\\$&')+'\\\\{([^}]*)\\\\}'));return m?m[1]:null;};"
        "const token=(decls,prop)=>{const m=(decls||'').match(new RegExp(prop+':([^;}]*)'));return m?m[1]:null;};"
        "const root=rule(':root')||'';"
        "const pads={compact:token(rule('html[data-density=compact]'),'--pad'),"
        "comfortable:token(root,'--pad'),spacious:token(rule('html[data-density=spacious]'),'--pad')};"
        "const gaps={tight:token(rule('html[data-spacing=tight]'),'--gap'),"
        "standard:token(rule('html[data-spacing=standard]'),'--gap'),"
        "relaxed:token(rule('html[data-spacing=relaxed]'),'--gap')};"
        "const html=C.appearanceSettings({snapshot:null,mode:'real',prefs:D.validatePrefs(null),state:{}});"
        "const cells=[...html.matchAll(/<div class=\"preset-compare-cell\" style=\"([^\"]*)\"><span class=\"meta\">([^<]*)<\\/span>/g)]"
        ".map(m=>({scope:m[1],label:m[2]}));"
        "const scopeOf=(label)=>{const c=cells.find(x=>x.label.indexOf(label)===0);return c?c.scope:null;};"
        "console.log('RESULT::'+JSON.stringify({"
        "pads:pads,gaps:gaps,cellScopes:cells.map(c=>c.scope),"
        "densityCellsPadOnly:scopeOf('Compact')==='--pad:'+pads.compact"
        "&&scopeOf('Comfortable')==='--pad:'+pads.comfortable"
        "&&scopeOf('Spacious')==='--pad:'+pads.spacious,"
        "spacingCellsGapOnly:scopeOf('Tight')==='--gap:'+gaps.tight"
        "&&scopeOf('Standard')==='--gap:'+gaps.standard"
        "&&scopeOf('Relaxed')==='--gap:'+gaps.relaxed,"
        "noCellScopesTheOtherToken:cells.every(c=>"
        "(c.scope.indexOf('--pad:')===0&&c.scope.indexOf('--gap')<0)"
        "||(c.scope.indexOf('--gap:')===0&&c.scope.indexOf('--pad')<0)),"
        "densityRulesDeclareNoGap:token(rule('html[data-density=compact]'),'--gap')===null"
        "&&token(rule('html[data-density=spacious]'),'--gap')===null,"
        "allSpacingPresetsExplicit:!!(gaps.tight&&gaps.standard&&gaps.relaxed)"
        "&&gaps.standard===token(root,'--gap'),"
        "cssUsesSharedPrimitives:css.includes('.preset-compare-cell .preview-list')}));"
    )
    out = result_of(node(script))
    for flag in ("densityCellsPadOnly", "spacingCellsGapOnly", "noCellScopesTheOtherToken",
                 "densityRulesDeclareNoGap", "allSpacingPresetsExplicit",
                 "cssUsesSharedPrimitives"):
        assert out[flag] is True, (flag, out)
    assert len(out["cellScopes"]) == 6, out
    assert all(out["pads"].values()), out
    assert len(set(out["gaps"].values())) == 3, out


def test_computed_token_readout_reads_real_geometry_not_pref_strings() -> None:
    """The readout is rewired to actual resolved geometry: stack row gap comes from a
    real .page-stack/.grid (never #page-content), graph density from the resolved CSS of
    a real chart/detail element (never the stored pref string), plus resolved secondary
    text — while staying DOM textContent only."""
    app = (MC / "app.js").read_text(encoding="utf-8")
    region_start = app.index("function readComputedTokens")
    region = app[region_start:app.index("/* --- routing", region_start)]
    assert "$('#page-content .page-stack') || $('#page-content .grid')" in region
    assert "getComputedStyle($('#page-content'))" not in region, \
        "the flex container #page-content is not the page rhythm source"
    assert "prefs.graphs" not in region, "graph density must come from resolved CSS, not the pref"
    assert "$('#page-content .histogram')" in region and "$('#page-content .secondary-chart')" in region
    assert "$('#page-content .preview-secondary') || $('#page-content .secondary')" in region
    assert "gridTemplateColumns" in region, "the live sidebar width still comes from the shell grid"
    assert "createElement" in region and "textContent" in region
    assert "innerHTML" not in region and "insertAdjacentHTML" not in region


def test_domain_motion_comment_and_allowlist_agree() -> None:
    m = re.search(r"motion:\s*\[([^\]]*)\]", DOMAIN)
    assert m and [v.strip().strip("'") for v in m.group(1).split(",")] == ["system", "reduce"]
    assert "+off" not in DOMAIN, "no stale 'off gains a choice' prose may remain in domain.js"



def test_settings_heading_and_readback_value_hierarchy_are_readable(node) -> None:
    html = result_of(node(
        "const html=C.appearanceSettings({snapshot:null,mode:'real',prefs:D.validatePrefs(null),state:{}});"
        "console.log('RESULT::'+JSON.stringify({html}));"
    ))["html"]
    assert "Accessibility &amp; interaction defaults" in html
    assert "Accessibility &amp;amp; interaction defaults" not in html
    token_values = re.findall(r"\.token-grid b\{font-size:([^;}]+)", TOKENS)
    heading = re.search(r"h2\{font-size:([^;}]+)", TOKENS)
    assert token_values and heading
    def computed_px(expression: str, scale: float = 1.0) -> float:
        match = re.fullmatch(r"calc\((\d+(?:\.\d+)?)px \* var\(--scale\)\)", expression)
        assert match, expression
        return float(match.group(1)) * scale

    token_size = computed_px(token_values[-1])
    heading_size = computed_px(heading.group(1))
    assert token_size < heading_size, "computed-token values stay below computed heading size at the default scale"


def test_settings_compare_cells_fit_sample_labels_on_one_line_at_desktop() -> None:
    assert re.search(r"\.preset-compare-row\{[^}]*grid-template-columns:repeat\(2,minmax\(0,1fr\)\)", TOKENS)
    assert re.search(r"\.preset-compare-cell \.preview-list-row b\{[^}]*white-space:nowrap", TOKENS)


def test_global_readability_floor_and_compact_settings_rows() -> None:
    assert ".meta{font-size:11px" in TOKENS
    assert ".tiny{font-size:11px" in TOKENS
    assert ".mono{font-family:var(--mono);font-size:11px" in TOKENS
    assert re.search(r"\.preferences \.setting-row\{[^}]*min-height:52px[^}]*padding:4px 0", TOKENS)
    assert re.search(r"\.preferences \.setting-row select\{[^}]*min-height:44px", TOKENS)
    small_sizes = [float(value) for value in re.findall(r"font-size:\s*(?:calc\()?([0-9]+(?:\.[0-9]+)?)px", TOKENS) if float(value) < 11]
    small_shorthands = [float(value) for value in re.findall(r"font:\s*(?:calc\()?([0-9]+(?:\.[0-9]+)?)px", TOKENS) if float(value) < 11]
    assert not small_sizes and not small_shorthands
