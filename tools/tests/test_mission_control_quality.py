"""Mission Control Quality ingress — raw mission record validation, end to end.

Every control here drives the ACTUAL browser modules (fixture.js, domain.js,
components.js, pages.js) inside a fresh Node ``vm`` context — no network, no
browser, no stubbed renderer — from raw snapshots built by ``MCFixture.snapshot()``
and pushed through ``validateSnapshot`` before the Quality / Overview pages render.
What these controls hold the implementation to:

*   a mission row (capability, task, review, gate) whose fields exist only on a
    prototype chain is unreadable: it is refused through the broken path, never
    normalized into a placeholder record and never counted;
*   malformed review/gate rows (arrays, primitives, null, empty objects,
    non-string id or state) are refused, not renamed to ``review``/``gate`` with
    an ``unknown`` state — the reading is PARTIAL when its source declares
    PARTIAL and UNAVAILABLE otherwise;
*   a review/gate state spelled like an inherited Object property
    (``constructor``, ``__proto__``, ``toString``) is a legitimate own value: it
    is kept verbatim and counted exactly once, with no ``function Object()`` /
    ``native code`` text ever reaching markup;
*   verification prose is bounded text forever — ``9999 tests passed`` never
    becomes a counter, and markup in a verification value is escaped, not HTML;
*   the Overview state tally counts every project exactly once through a
    null-prototype accumulator, so inherited-name states cannot vanish or turn
    the heading into non-numeric junk;
*   an established zero, a PARTIAL reading, a STALE reading and an unknown
    reading stay four distinct verdicts, exactly as before;
*   the Quality record summary states its coverage before any number: a zero
    is "established" only when every selected project supplies a complete,
    FRESH, AVAILABLE reading, and a selection that is PARTIAL, STALE,
    undateable or UNAVAILABLE anywhere is named with its count and makes any
    positive count a lower bound of the validated subset;
*   every declared per-task row is validated and counted over its full array
    before any show bound is applied — a malformed row past the bound refuses
    the reading, a valid row past it keeps its count, and rows a bound keeps
    out of the lists are disclosed, never silently lost.
"""

from __future__ import annotations

import pathlib
import re
import subprocess

import pytest

from node_runtime import node_executable

HERE = pathlib.Path(__file__).resolve().parent
MC = HERE.parent / "mission_control"

_SCRIPT = r"""
'use strict';
/* One group per run (argv[1]); every assertion names a rule, never a copy of the markup. */
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const MC = '__MC__';
const GROUP = process.argv[1] || '';

let checks = 0;
let failures = 0;
function ok(cond, rule) {
  checks++;
  if (cond) return true;
  failures++;
  console.error('FAIL: ' + rule);
  return false;
}
function eq(a, b, rule) { return ok(a === b, rule + ' (expected ' + JSON.stringify(b) + ', got ' + JSON.stringify(a) + ')'); }
function includes(hay, needle, rule) { return ok(typeof hay === 'string' && hay.includes(needle), rule + ' — missing ' + JSON.stringify(needle)); }
function excludes(hay, needle, rule) { return ok(typeof hay === 'string' && !hay.includes(needle), rule + ' — must NOT contain ' + JSON.stringify(needle)); }
function occurs(hay, needle, n, rule) { return ok(typeof hay === 'string' && hay.split(needle).length - 1 === n, rule + ' — expected ' + n + ' occurrence(s) of ' + JSON.stringify(needle)); }

/* The browser modules are global-attaching IIFEs: a fresh vm context IS their window. */
const sandbox = vm.createContext({});
for (const f of ['fixture.js', 'domain.js', 'components.js', 'pages.js']) {
  vm.runInContext(fs.readFileSync(path.join(MC, f), 'utf8'), sandbox, { filename: f });
}
const D = sandbox.MCDomain;
const C = sandbox.MCComponents;
const P = sandbox.MCPages;
const F = sandbox.MCFixture;

const NOW = Date.parse('2026-10-22T10:00:00+00:00');
const validate = (raw) => D.validateSnapshot(raw, NOW);
const SUMMARY = /Mission review\/gate records by state[^<]*/;
const summaryOf = (page) => { const m = String(page).match(SUMMARY); return m ? m[0] : null; };

/* One-project raw snapshot: the fixture's first project, fresh and unfrozen. */
function rawOne() {
  const raw = F.snapshot();
  raw.projects = [raw.projects[0]];
  return raw;
}
function missionTasks(raw) { return raw.projects[0].mission.capabilities.flatMap((c) => c.tasks); }
function realCtx(snap, state) {
  return {
    snapshot: snap, mode: 'real', prefs: D.validatePrefs(null),
    state: Object.assign({ query: '', gitScope: 'all', qualityProject: 'all' }, state || {}),
    project: snap.projects[0],
  };
}
const qualityPage = (snap, state) => String(P.quality(realCtx(snap, state)));
const overviewPage = (snap) => String(P.overview(realCtx(snap)));
const projectCards = (page) => String(page).split('class="panel project-card"').length - 1;

/* --- group 1: a task whose fields are only inherited is never counted ---------------- */
function inheritedTaskRowIsNeverCounted() {
  const raw = rawOne();
  const first = missionTasks(raw)[0];
  raw.projects[0].mission.capabilities[0].tasks[0] = Object.create(Object.assign({}, first));
  const v = validate(raw);
  ok(v.ok, 'the snapshot itself still validates');
  const reading = v.snapshot.projects[0].mission;
  ok(reading.availability !== 'AVAILABLE', 'a task row with only inherited fields is refused, not accepted');
  eq(reading.mission, undefined, 'the inherited task never becomes a mission record population');
  includes(reading.reason, 'could not be read', 'the refusal names the unreadable rows');
  eq(D.projectMission(v.snapshot.projects[0]).known, false, 'no acceptance is measured over an unreadable population');
  const declaredPartial = rawOne();
  declaredPartial.projects[0].mission.capabilities[0].tasks[0] = Object.create(Object.assign({}, first));
  declaredPartial.projects[0].mission.availability = 'PARTIAL';
  declaredPartial.projects[0].mission.reason = 'a population bound truncated the reading';
  const p = validate(declaredPartial).snapshot.projects[0].mission;
  eq(p.availability, 'PARTIAL', 'a source declaring PARTIAL keeps PARTIAL over its unreadable rows');
  eq(p.mission, undefined, 'PARTIAL carries no half-read population either');

  /* `accepted` is honored only as an OWN true: the row itself stays valid without it. */
  const inheritedAccepted = rawOne();
  const cap0 = inheritedAccepted.projects[0].mission.capabilities[0];
  const t0 = cap0.tasks[0];
  cap0.tasks[0] = Object.assign(Object.create({ accepted: true }), {
    id: t0.id, title: t0.title, state: 'verified',
    execution: { completed: 8, required: 8 }, workers: [], reviews: [], gates: [], dependencies: [],
  });
  const va = validate(inheritedAccepted);
  const ma = va.snapshot.projects[0].mission;
  eq(ma.availability, 'AVAILABLE', 'an own id/state row with an inherited accepted flag is still readable');
  eq(ma.mission.capabilities[0].tasks[0].accepted, false, 'an inherited accepted:true never accepts a task');
  const baseline = D.projectMission(validate(rawOne()).snapshot.projects[0]);
  const pm = D.projectMission(va.snapshot.projects[0]);
  ok(pm.known && pm.accepted === baseline.accepted - 1, 'only the own-flag task drops out of acceptance, the population stays complete');
}

/* --- group 2: inherited review and gate rows are never counted ------------------------ */
function inheritedReviewAndGateRowsAreNeverCounted() {
  const raw = rawOne();
  const t = missionTasks(raw)[0];
  t.reviews = [Object.create({ id: 'rev-inherited', state: 'passed' })];
  t.gates = [Object.create({ id: 'gate-inherited', state: 'pending' })];
  const v = validate(raw);
  ok(v.ok, 'the snapshot still validates');
  const reading = v.snapshot.projects[0].mission;
  ok(reading.availability !== 'AVAILABLE', 'inherited-only review/gate rows refuse the mission reading');
  eq(reading.mission, undefined, 'no normalized record population survives inherited rows');
  excludes(JSON.stringify(reading), 'rev-inherited', 'the inherited review id is never counted');
  excludes(JSON.stringify(reading), 'gate-inherited', 'the inherited gate id is never counted');
  const q = qualityPage(v.snapshot);
  includes(summaryOf(q) || '', 'unavailable', 'the Quality summary states it is unavailable');
  excludes(summaryOf(q) || '', ': 0 ', 'unavailable is never rendered as a zero count');
  const e = String(P.execution(realCtx(v.snapshot)));
  excludes(e, 'rev-inherited', 'the execution tree never renders the inherited review');
  excludes(e, 'gate-inherited', 'the execution tree never renders the inherited gate');
}

/* --- group 3: malformed review rows are refused, never renamed ------------------------ */
function malformedReviewRowsAreRefusedNotRenamed() {
  const badRows = [[], {}, null, 5, 'passed', { id: [], state: 'passed' }, { id: 'valid', state: 5 }];
  const raw = rawOne();
  missionTasks(raw)[0].reviews = badRows;
  const v = validate(raw);
  const reading = v.snapshot.projects[0].mission;
  ok(reading.availability !== 'AVAILABLE', 'malformed review rows never leave the reading AVAILABLE');
  eq(reading.availability, 'UNAVAILABLE', 'a source without its own PARTIAL verdict reads UNAVAILABLE');
  eq(reading.mission, undefined, 'no malformed row becomes a counted record');
  includes(reading.reason, '7 declared mission row(s) could not be read', 'the refusal names all seven unreadable rows');
  excludes(JSON.stringify(reading), '"review"', 'no row is renamed to a review placeholder id');
  excludes(JSON.stringify(reading), '"gate"', 'no row is renamed to a gate placeholder id');
  excludes(JSON.stringify(reading), '"unknown"', 'no non-string state is normalized to unknown');
  const partialRaw = rawOne();
  partialRaw.projects[0].mission.capabilities[0].tasks[0].reviews = badRows;
  partialRaw.projects[0].mission.availability = 'PARTIAL';
  partialRaw.projects[0].mission.reason = 'bound truncated';
  const p = validate(partialRaw).snapshot.projects[0].mission;
  eq(p.availability, 'PARTIAL', 'a PARTIAL-declaring source keeps PARTIAL over malformed rows');
  includes(p.reason, 'bound truncated', 'the source reason is kept');
  includes(p.reason, '7 declared mission row(s)', 'the row refusal is appended');
  eq(p.mission, undefined, 'PARTIAL never charts the readable subset either');
}

/* --- group 4: own states named like inherited Object properties are counted verbatim -- */
function ownPrototypeNamedStatesAreCountedVerbatim() {
  const raw = rawOne();
  const tasks = missionTasks(raw);
  for (const t of tasks) { t.reviews = []; t.gates = []; }
  const specials = ['constructor', '__proto__', 'toString'];
  specials.forEach((s, i) => { tasks[i].reviews = [{ id: 'rev-' + (i + 1), state: s }]; });
  const v = validate(raw);
  ok(v.ok, 'the snapshot still validates');
  const reading = v.snapshot.projects[0].mission;
  eq(reading.availability, 'AVAILABLE', 'own-value states keep the mission reading AVAILABLE');
  eq(reading.mission.capabilities[0].tasks[0].reviews[0].state, 'constructor', 'the state is kept verbatim, not coerced');
  eq(reading.mission.capabilities[0].tasks[1].reviews[0].state, '__proto__', 'a __proto__ state is an own record value');
  eq(reading.mission.capabilities[0].tasks[2].reviews[0].state, 'toString', 'a toString state is an own record value');
  const page = qualityPage(v.snapshot);
  const summary = summaryOf(page);
  ok(!!summary, 'the Quality page renders the mission review/gate summary');
  ok(/: 1 __proto__ · 1 constructor · 1 toString\.$/.test(summary), 'each special state is counted exactly once, sorted deterministically: ' + summary);
  excludes(page, 'function Object', 'no Object constructor function text reaches the page');
  excludes(page, 'native code', 'no native-code text reaches the page');
  excludes(page, '[object Object]', 'no coerced object text reaches the page');
  /* The same page still escapes a state-shaped value into text, never markup. */
  const withMarkup = rawOne();
  const ts = missionTasks(withMarkup);
  for (const t of ts) { t.reviews = []; t.gates = []; }
  ts[0].reviews = [{ id: 'rev-x', state: '<img src=x>' }];
  const mq = qualityPage(validate(withMarkup).snapshot);
  includes(mq, '&lt;img src=x&gt;', 'a markup-shaped state is escaped in the summary');
  excludes(mq, '<img src=x', 'a markup-shaped state is never live markup');
}

/* --- group 5: verification prose is never a counter ----------------------------------- */
function verificationProseIsNeverACounter() {
  const raw = rawOne();
  raw.projects[0].verification = [{ name: 'suite · regression', value: '9999 tests passed, 0 failed (declared text)' }];
  const page = qualityPage(validate(raw).snapshot);
  includes(page, '9999 tests passed', 'the declared verification text stays visible verbatim');
  includes(page, 'suite · regression', 'the verification row keeps its own name as text');
  occurs(page, '9999', 1, 'the prose number appears exactly once — only as text, never as a counter');
  excludes(summaryOf(page) || '', '9999', 'the mission record summary never counts prose');
  includes(summaryOf(page) || '', '1 active · 1 pending', 'the only counter on the page is the validated mission record summary');
  excludes(page, '9999 passed', 'no check-passed metric is derived from the prose');
}

/* --- group 6: markup in a verification value is escaped, not markup ------------------- */
function verificationMarkupIsEscaped() {
  const raw = rawOne();
  raw.projects[0].verification = [{ name: 'suite · injection', value: '<img src=x onerror=alert(1)>' }];
  const page = qualityPage(validate(raw).snapshot);
  includes(page, '&lt;img src=x onerror=alert(1)&gt;', 'the injection attempt renders as escaped text');
  includes(page, 'suite · injection', 'the verification row keeps its own name as text');
  occurs(page, 'alert(1)', 1, 'the payload text appears exactly once, escaped');
  occurs(page, '&lt;img', 1, 'the escaped form appears exactly once');
  excludes(page, '<img src=x', 'no verification value becomes live markup');
  excludes(page, 'onerror=alert(1)>', 'the raw handler never closes a tag');
}

/* --- group 6b: typed evidence cards preserve declarations without interpreting prose --- */
function typedVerificationCardsStayReadableAndSafe() {
  const raw = rawOne();
  raw.projects[0].verification = [
    { name: 'acceptance_repairs', value: '{"schema":"rp-mission-1"}', kind: 'record', schema: 'rp-mission-1',
      summary: { scope: 'release scope', observed_at: '2026-10-22T09:30:00Z', population_id: 'pop-1', complete: true, declared_tasks: 4, capabilities: 2 },
      detail: '{\n  "scope": "release scope"\n}', detail_truncated: false },
    { name: 'coordination', value: '{}', kind: 'record', schema: 'rp-coordination-1',
      summary: { mode: 'parallel', observed_at: '2026-10-22T09:30:00Z', assignments: 2 }, detail: '{}', detail_truncated: false },
    { name: 'integration', value: '9999 tests passed; pending native gate', kind: 'text', schema: null,
      summary: { status: '9999 tests passed; pending native gate' }, detail: '9999 tests passed; pending native gate', detail_truncated: false },
    { name: 'unknown', value: '{}', kind: 'record', schema: 'rp-foreign-2',
      summary: { fields: ['a', 'b'], scalars: { a: '<b>safe</b>' } }, detail: '{"a":"<b>safe</b>"}', detail_truncated: true },
  ];
  const page = qualityPage(validate(raw).snapshot);
  includes(page, 'Acceptance Repairs', 'the evidence key becomes a readable title');
  includes(page, 'acceptance_repairs', 'the original evidence key remains visible');
  includes(page, 'continuation evidence · mission record', 'mission evidence type is clear');
  includes(page, 'coordination record', 'coordination evidence type is clear');
  includes(page, 'text', 'plain text evidence type is clear');
  includes(page, '9999 tests passed; pending native gate', 'declared text stays verbatim');
  includes(page, 'release scope', 'mission scope is shown');
  includes(page, '2026-10-22T09:30:00Z', 'exact timestamp is kept in the time title or datetime');
  includes(page, '22 Oct 11:30', 'timestamp display follows the selected Europe/Rome timezone');
  includes(page, '<details><summary>View technical details</summary><pre>{\n  &quot;scope&quot;: &quot;release scope&quot;\n}</pre>', 'the inspector contains escaped original detail');
  includes(page, 'Technical detail truncated.', 'truncated detail is disclosed');
  includes(page, 'structured record · 2 fields', 'unknown schema uses the safe fields fallback');
  includes(page, '&lt;b&gt;safe&lt;/b&gt;', 'markup in summary/detail fields is escaped');
  excludes(page, '<b>safe</b>', 'unknown evidence cannot inject markup');
  excludes(summaryOf(page) || '', '9999', 'text is not counted in mission review/gate coverage');
  excludes(page, '9999 passed', 'text is never re-labelled as passed checks');

  const inherited = rawOne();
  inherited.projects[0].verification = [Object.create({ name: 'inherited', value: '<img src=x>', kind: 'text', summary: { status: 'x' } })];
  const safe = qualityPage(validate(inherited).snapshot);
  excludes(safe, '<img src=x', 'inherited verification fields never reach markup');
}

/* --- group 7: the Overview state tally counts every project exactly once -------------- */
function overviewStateTallyCountsEveryProjectOnce() {
  const withStates = (states) => {
    const raw = F.snapshot();
    states.forEach((s, i) => { raw.projects[i % raw.projects.length].state = s; });
    return raw;
  };
  const a = overviewPage(validate(withStates(['constructor', 'READY', 'READY'])).snapshot);
  includes(a, '<h2>READY</h2>', 'the modal state wins the heading');
  eq(projectCards(a), 3, 'constructor + READY + READY tallies three projects, none lost');
  includes(a, '3 registered project readings', 'the project count stays numeric');
  excludes(a, 'function Object', 'no constructor-function text in the heading');
  excludes(a, 'native code', 'no native-code text in the heading');

  const b = overviewPage(validate(withStates(['__proto__', '__proto__', 'READY'])).snapshot);
  includes(b, '<h2>__proto__</h2>', 'a __proto__-named state is a real state and can headline');
  eq(projectCards(b), 3, '__proto__ x2 + READY tallies three projects, none vanish into a prototype');
  includes(b, '3 registered project readings', 'the tally total stays three');

  const c = F.snapshot();
  const extra = Object.assign({}, c.projects[0], { id: 'fourth', name: 'Fourth Project' });
  c.projects = [c.projects[0], c.projects[1], c.projects[2], extra];
  ['hasOwnProperty', 'hasOwnProperty', 'hasOwnProperty', 'READY'].forEach((s, i) => { c.projects[i].state = s; });
  const cp = overviewPage(validate(c).snapshot);
  includes(cp, '<h2>hasOwnProperty</h2>', 'a hasOwnProperty-named state can headline');
  eq(projectCards(cp), 4, 'hasOwnProperty x3 + READY tallies four projects exactly once each');
  includes(cp, '4 registered project readings', 'the tally total stays four');
  excludes(cp, 'function Object', 'no inherited-name state leaks function text');
}

/* --- group 8: zero, PARTIAL, STALE and unknown readings stay distinct ----------------- */
function distinctReadingsStayDistinct() {
  const zero = rawOne();
  for (const t of missionTasks(zero)) { t.state = 'queued'; t.accepted = false; }
  const z = validate(zero).snapshot.projects[0];
  const zp = D.projectMission(z);
  ok(z.mission.availability === 'AVAILABLE' && zp.known && zp.accepted === 0 && zp.percent === 0,
    'an established zero acceptance over a complete population stays a measured zero');
  includes(summaryOf(qualityPage(validate(zero).snapshot)) || '', 'Mission review/gate records by state',
    'a zero-acceptance population still summarizes its validated records');

  const partial = rawOne();
  partial.projects[0].mission.availability = 'PARTIAL';
  partial.projects[0].mission.reason = 'a population bound truncated the reading';
  const pp = validate(partial).snapshot.projects[0];
  const ppm = D.projectMission(pp);
  eq(pp.mission.availability, 'PARTIAL', 'a PARTIAL source verdict is honored');
  eq(ppm.known, false, 'PARTIAL measures no acceptance');
  includes(ppm.reason, 'a population bound truncated the reading', 'PARTIAL carries its own reason, distinct from every other verdict');

  const stale = rawOne();
  stale.projects[0].mission.freshness = 'STALE';
  stale.projects[0].mission.observed_at = '2026-09-01T00:00:00+00:00';
  const sp = validate(stale).snapshot.projects[0];
  const spm = D.projectMission(sp);
  eq(sp.mission.availability, 'AVAILABLE', 'a STALE reading is still measurable history');
  ok(spm.known && spm.historical === true && spm.freshness === 'STALE', 'STALE stays explicitly historical, never current');

  const absent = rawOne();
  absent.projects[0].mission = null;
  const ap = validate(absent).snapshot.projects[0];
  const apm = D.projectMission(ap);
  eq(ap.mission.availability, 'UNAVAILABLE', 'a missing contract is UNAVAILABLE');
  eq(apm.known, false, 'UNAVAILABLE measures nothing');
  includes(apm.reason, 'no mission contract supplied', 'UNAVAILABLE names its own reason');
  const ua = summaryOf(qualityPage(validate(absent).snapshot)) || '';
  includes(ua, 'unavailable', 'the Quality summary says unavailable when no validated reading exists');
  excludes(ua, ': 0 ', 'unavailable is never printed as a zero');

  const undateable = rawOne();
  undateable.projects[0].mission.freshness = 'UNKNOWN';
  const up = validate(undateable).snapshot.projects[0];
  const upm = D.projectMission(up);
  eq(up.mission.availability, 'AVAILABLE', 'rows stay visible behind an undateable moment');
  eq(upm.known, false, 'an undateable population draws no current acceptance');
  includes(upm.reason, 'undateable', 'the unknown-freshness verdict is its own reason, distinct from PARTIAL, STALE and UNAVAILABLE');

  const verdicts = [zp.known + ':' + zp.percent, ppm.known + ':' + ppm.reason, spm.known + ':' + spm.freshness, apm.known + ':' + apm.reason, upm.known + ':' + upm.reason];
  eq(new Set(verdicts).size, verdicts.length, 'every reading verdict stays pairwise distinct');
}

/* --- group 9: a zero is established only over complete, fresh coverage ---------------- */
function zeroIsEstablishedOnlyOverCompleteCoverage() {
  const noRecords = (over) => {
    const raw = rawOne();
    for (const t of missionTasks(raw)) { t.reviews = []; t.gates = []; }
    if (over) Object.assign(raw.projects[0].mission, over);
    return raw;
  };
  const summaryWith = (over) => summaryOf(qualityPage(validate(noRecords(over)).snapshot)) || '';

  const partial = summaryWith({ availability: 'PARTIAL', reason: 'a population bound truncated the reading' });
  includes(partial, 'coverage: 1 of 1 selected projects validated', 'a PARTIAL reading still states its coverage');
  includes(partial, 'PARTIAL', 'PARTIAL is named as the qualification on the coverage');
  includes(partial, '0 records in the validated subset', 'a PARTIAL zero names the subset it is a zero of');
  includes(partial, 'not an established zero', 'a PARTIAL zero is explicitly not established');
  excludes(partial, '— an established zero', 'no wording claims the PARTIAL zero is established');

  const stale = summaryWith({ freshness: 'STALE', observed_at: '2026-09-01T00:00:00+00:00' });
  includes(stale, 'coverage: 1 of 1 selected projects validated', 'a STALE reading still states its coverage');
  includes(stale, 'STALE', 'STALE is named as the qualification on the coverage');
  includes(stale, 'not an established zero', 'a STALE zero is not an established zero');
  excludes(stale, '— an established zero', 'no wording claims the STALE zero is established');

  const undateable = summaryWith({ freshness: 'UNKNOWN' });
  includes(undateable, 'coverage: 1 of 1 selected projects validated', 'an undateable reading still states its coverage');
  includes(undateable, 'UNKNOWN freshness', 'the undateable qualification is named');
  includes(undateable, 'not an established zero', 'an undateable zero is not an established zero');
  excludes(undateable, '— an established zero', 'no wording claims the undateable zero is established');

  const absent = rawOne();
  for (const t of missionTasks(absent)) { t.reviews = []; t.gates = []; }
  absent.projects[0].mission = null;
  const unavailable = summaryOf(qualityPage(validate(absent).snapshot)) || '';
  includes(unavailable, 'unavailable', 'an UNAVAILABLE selection keeps the unavailable summary');
  includes(unavailable, 'Absence is not a zero', 'absence is still spelled out as not a zero');
  excludes(unavailable, '— an established zero', 'an UNAVAILABLE selection never establishes a zero');

  /* only a selection that is AVAILABLE, complete and FRESH everywhere may claim a zero */
  const established = summaryWith(null);
  includes(established, 'coverage: 1 of 1 selected projects validated', 'the complete selection states its coverage');
  includes(established, '— an established zero', 'a zero over complete, fresh coverage is an established zero');
}

/* --- group 10: coverage names every selection that contributed nothing ----------------- */
function coverageNamesEveryExcludedSelection() {
  const three = F.snapshot();
  three.projects[1].mission = null; /* the middle selection contributes nothing */
  const v = validate(three);
  ok(v.ok, 'the three-selection snapshot still validates');
  const s = summaryOf(qualityPage(v.snapshot)) || '';
  includes(s, 'coverage: 2 of 3 selected projects validated', 'the summary states coverage 2 of 3');
  includes(s, '1 UNAVAILABLE', 'the state that contributed nothing is named with its count');
  includes(s, 'lower bound', 'the counts are labelled a lower bound while coverage is incomplete');
  excludes(s, 'coverage: 3 of 3', 'an absent reading is never counted as covered');
  /* the count equals exactly the two validated selections' records — nothing lost, nothing invented */
  const two = F.snapshot();
  two.projects = [two.projects[0], two.projects[2]];
  const s2 = summaryOf(qualityPage(validate(two).snapshot)) || '';
  const counted = (text) => (String(text).match(/(\d+) records? /) || [])[1];
  eq(counted(s), counted(s2), 'the lower bound equals the two validated selections alone: ' + s + ' vs ' + s2);
  /* DEMO mode is untouched by the coverage wording */
  const demo = validate(F.snapshot()).snapshot;
  const demoPage = String(P.quality({
    snapshot: demo, mode: 'demo', prefs: D.validatePrefs(null),
    state: { query: '', gitScope: 'all', qualityProject: 'all' }, project: demo.projects[0],
  }));
  includes(demoPage, 'Latest synthetic check suites', 'DEMO keeps its own synthetic suites');
  excludes(demoPage, 'selected projects validated', 'DEMO never borrows the REAL coverage wording');
}

/* --- group 11: every declared row is validated and counted before any show bound ------- */
function validationPrecedesAnyDisplayBound() {
  const rows = (n, state) => Array.from({ length: n }, (_, i) => ({ id: 'rev-' + (i + 1), state: state || 'passed' }));
  const raw = rawOne();
  for (const t of missionTasks(raw)) { t.reviews = []; t.gates = []; }
  missionTasks(raw)[0].reviews = rows(12);
  const v = validate(raw);
  ok(v.ok, 'the snapshot still validates');
  const reading = v.snapshot.projects[0].mission;
  eq(reading.availability, 'AVAILABLE', 'twelve well-formed rows keep the reading AVAILABLE');
  const task = reading.mission.capabilities[0].tasks[0];
  eq(task.reviewTotal, 12, 'every validated review row is counted');
  eq(task.reviews.length, 8, 'the rendered list keeps its show bound');
  eq(task.reviewDropped, 4, 'the rows past the show bound are carried as dropped');
  const s = summaryOf(qualityPage(v.snapshot)) || '';
  includes(s, '12 passed', 'the summary counts all twelve validated rows');
  includes(s, '12 records over the validated populations', 'the total loses no row to the bound');
  includes(s, '4 validated record(s) beyond the per-task display bound', 'dropped rows are disclosed');
  /* workers and dependencies follow the same rule: fully counted, bounded only for display */
  const t0 = missionTasks(raw)[0];
  t0.workers = Array.from({ length: 12 }, (_, i) => 'w-' + (i + 1));
  t0.dependencies = Array.from({ length: 20 }, (_, i) => 'dep-' + (i + 1));
  const v2 = validate(raw);
  const t2 = v2.snapshot.projects[0].mission.mission.capabilities[0].tasks[0];
  eq(t2.workerTotal, 12, 'every declared worker id is counted');
  eq(t2.workers.length, 8, 'the worker list keeps its show bound');
  eq(t2.workerDropped, 4, 'dropped worker ids are carried');
  eq(t2.dependencyTotal, 20, 'every declared dependency is counted');
  eq(t2.dependencies.length, 16, 'the dependency list keeps its show bound');
  eq(t2.dependencyDropped, 4, 'dropped dependencies are carried');
  eq(v2.snapshot.projects[0].mission.availability, 'AVAILABLE', 'bounded-but-valid rows never refuse the reading');
  /* a malformed worker or dependency row past the show bound is still refused */
  t0.workers[10] = 5;
  ok(validate(raw).snapshot.projects[0].mission.availability !== 'AVAILABLE', 'a malformed worker row past the show bound refuses the reading');
  t0.workers[10] = 'w-11';
  t0.dependencies[18] = {};
  const refused = validate(raw).snapshot.projects[0].mission;
  ok(refused.availability !== 'AVAILABLE', 'a malformed dependency row past the show bound refuses the reading');
  includes(refused.reason || '', 'could not be read', 'the refusal names the unreadable row');
}

/* --- group 12 (adversarial control): truncation order — malformed rows past the old bound */
function truncationOrderDetectsMalformedPastTheBound() {
  const rows = (n) => Array.from({ length: n }, (_, i) => ({ id: 'rev-' + (i + 1), state: 'passed' }));
  const withBadAt = (field, index) => {
    const raw = rawOne();
    for (const t of missionTasks(raw)) { t.reviews = []; t.gates = []; }
    const r = rows(index + 1);
    r[index] = { id: 'broken-row', state: 5 }; /* a non-string state is never a record */
    missionTasks(raw)[0][field] = r;
    const v = validate(raw);
    return { reading: v.snapshot.projects[0].mission, snapshot: v.snapshot };
  };
  const at8 = withBadAt('reviews', 8);
  ok(at8.reading.availability !== 'AVAILABLE', 'a malformed review row at index 8, just past the old eight-row bound, is detected');
  includes(at8.reading.reason || '', 'could not be read', 'the refusal names the unreadable row');
  const at15 = withBadAt('reviews', 15);
  ok(at15.reading.availability !== 'AVAILABLE', 'a malformed review row at index 15 is detected');
  eq(at15.reading.mission, undefined, 'no half-validated population survives');
  includes(summaryOf(qualityPage(at15.snapshot)) || '', 'unavailable', 'the Quality summary refuses the selection');
  const gate9 = withBadAt('gates', 9);
  ok(gate9.reading.availability !== 'AVAILABLE', 'a malformed gate row at index 9 is detected too');
}

/* --- group 13 (adversarial control): an inherited execution is never a valid execution -- */
function inheritedExecutionIsNeverValid() {
  const reshape = (raw, execution) => {
    const t0 = missionTasks(raw)[0];
    raw.projects[0].mission.capabilities[0].tasks[0] = Object.assign(Object.create({}), {
      id: t0.id, title: t0.title, state: 'verified', accepted: true, execution,
      workers: [], reviews: [], gates: [], dependencies: [],
    });
    return validate(raw).snapshot.projects[0].mission;
  };
  /* the execution field itself lives only on the prototype: unobserved, never 8/8 */
  const rawField = rawOne();
  const protoExec = Object.create({ execution: { completed: 8, required: 8 } });
  const readingField = (() => {
    const t0 = missionTasks(rawField)[0];
    rawField.projects[0].mission.capabilities[0].tasks[0] = Object.assign(protoExec, {
      id: t0.id, title: t0.title, state: 'verified', accepted: true,
      workers: [], reviews: [], gates: [], dependencies: [],
    });
    return validate(rawField).snapshot.projects[0].mission;
  })();
  eq(readingField.availability, 'AVAILABLE', 'an inherited execution field leaves the task readable');
  eq(readingField.mission.capabilities[0].tasks[0].execution, null, 'an inherited execution is unobserved, never a declared 8/8');
  /* an own execution object whose counts are inherited: unknown, never measured */
  const readingCounts = reshape(rawOne(), Object.create({ completed: 8, required: 8 }));
  eq(readingCounts.availability, 'AVAILABLE', 'an own execution object with inherited counts leaves the task readable');
  eq(readingCounts.mission.capabilities[0].tasks[0].execution.completed, null, 'an inherited completed count never becomes a measured 8');
  eq(readingCounts.mission.capabilities[0].tasks[0].execution.required, null, 'an inherited required count never becomes a denominator');
  /* an own, well-formed execution still measures — the guard refuses only inheritance */
  const readingOwn = reshape(rawOne(), { completed: 3, required: 8 });
  eq(readingOwn.mission.capabilities[0].tasks[0].execution.completed, 3, 'an own execution keeps measuring');
  eq(D.projectMission(validate(rawOne()).snapshot.projects[0]).known, true, 'the untouched population still measures');
}

/* --- group 14 (adversarial control): prototype-only arrays are never data --------------- */
function prototypeOnlyArraysAreNeverData() {
  const raw = rawOne();
  for (const t of missionTasks(raw)) { t.reviews = []; t.gates = []; }
  const t0 = missionTasks(raw)[0];
  raw.projects[0].mission.capabilities[0].tasks[0] = Object.assign(Object.create({
    reviews: [{ id: 'proto-review', state: 'never-counted' }],
    gates: [{ id: 'proto-gate', state: 'never-counted' }],
    workers: ['proto-worker'],
  }), {
    id: t0.id, title: t0.title, state: 'verified', accepted: true, execution: null, dependencies: [],
  });
  const v = validate(raw);
  const reading = v.snapshot.projects[0].mission;
  eq(reading.availability, 'AVAILABLE', 'an inherited array field is unobserved, not a refusal');
  const task = reading.mission.capabilities[0].tasks[0];
  eq(task.reviews.length, 0, 'a prototype-only reviews array is never read as data');
  eq(task.gates.length, 0, 'a prototype-only gates array is never read as data');
  eq(task.workers.length, 0, 'a prototype-only workers array is never read as data');
  eq(task.reviewTotal, 0, 'no inherited record is counted');
  const s = summaryOf(qualityPage(v.snapshot)) || '';
  excludes(s, 'never-counted', 'no inherited record state reaches the summary');
  includes(s, '— an established zero', 'the zero over the real population stays established, proving nothing leaked in');
  /* a capability whose tasks array is only inherited is broken, never walked */
  const rawCap = rawOne();
  const cap = rawCap.projects[0].mission.capabilities[0];
  rawCap.projects[0].mission.capabilities[0] = Object.assign(Object.create({
    tasks: cap.tasks.map((x, i) => ({
      id: 'ghost-' + i, title: 'ghost', state: 'verified', accepted: true,
      workers: [], reviews: [], gates: [], dependencies: [],
    })),
  }), { id: cap.id, title: cap.title, dependencies: [] });
  const capReading = validate(rawCap).snapshot.projects[0].mission;
  ok(capReading.availability !== 'AVAILABLE', 'a capability whose tasks array is only inherited is refused');
  includes(capReading.reason || '', 'could not be read', 'the refusal names the unreadable capability');
  excludes(JSON.stringify(capReading), 'ghost-', 'no inherited task id is ever counted');
}

/* --- group 15 (adversarial control): an inherited task state is never counted ----------- */
function inheritedTaskStateIsNeverCounted() {
  const raw = rawOne();
  const t0 = missionTasks(raw)[0];
  raw.projects[0].mission.capabilities[0].tasks[0] = Object.assign(Object.create({ state: 'verified' }), {
    id: t0.id, title: t0.title, accepted: true,
    workers: [], reviews: [], gates: [], dependencies: [],
  });
  const v = validate(raw);
  const reading = v.snapshot.projects[0].mission;
  ok(reading.availability !== 'AVAILABLE', 'a task whose state exists only on the prototype is never counted');
  eq(reading.mission, undefined, 'no population is built over an inherited state');
  includes(reading.reason, 'could not be read', 'the refusal names the unreadable row');
  eq(D.projectMission(v.snapshot.projects[0]).known, false, 'no acceptance is measured over an inherited state');
  const q = summaryOf(qualityPage(v.snapshot)) || '';
  includes(q, 'unavailable', 'the Quality summary refuses to count the selection');
  excludes(q, 'verified', 'the inherited state value never reaches any rendered text');
}

const GROUPS = {
  'inherited-task-row-never-counted': inheritedTaskRowIsNeverCounted,
  'inherited-review-gate-rows-never-counted': inheritedReviewAndGateRowsAreNeverCounted,
  'malformed-review-rows-refused-not-renamed': malformedReviewRowsAreRefusedNotRenamed,
  'own-prototype-named-states-counted-verbatim': ownPrototypeNamedStatesAreCountedVerbatim,
  'verification-prose-never-a-counter': verificationProseIsNeverACounter,
  'verification-markup-is-escaped': verificationMarkupIsEscaped,
  'typed-verification-cards-readable-safe': typedVerificationCardsStayReadableAndSafe,
  'overview-state-tally-counts-every-project-once': overviewStateTallyCountsEveryProjectOnce,
  'distinct-mission-readings-stay-distinct': distinctReadingsStayDistinct,
  'zero-established-only-over-complete-coverage': zeroIsEstablishedOnlyOverCompleteCoverage,
  'coverage-names-every-excluded-selection': coverageNamesEveryExcludedSelection,
  'validation-precedes-any-display-bound': validationPrecedesAnyDisplayBound,
  'truncation-order-detects-malformed-past-bound': truncationOrderDetectsMalformedPastTheBound,
  'inherited-execution-is-never-valid': inheritedExecutionIsNeverValid,
  'prototype-only-arrays-are-never-data': prototypeOnlyArraysAreNeverData,
  'inherited-task-state-never-counted': inheritedTaskStateIsNeverCounted,
};

if (!GROUPS[GROUP]) {
  console.error('unknown group: ' + JSON.stringify(GROUP));
  process.exit(2);
}
try {
  GROUPS[GROUP]();
} catch (err) {
  failures++;
  console.error('FAIL: the group crashed: ' + (err && err.stack ? err.stack : err));
}
console.log('group ' + GROUP + ': checks: ' + checks + ', failures: ' + failures);
if (failures) { console.error('MISSION QUALITY INGRESS FAILED'); process.exit(1); }
console.log('MISSION QUALITY INGRESS PASSED');
"""

GROUPS = [
    "inherited-task-row-never-counted",
    "inherited-review-gate-rows-never-counted",
    "malformed-review-rows-refused-not-renamed",
    "own-prototype-named-states-counted-verbatim",
    "verification-prose-never-a-counter",
    "verification-markup-is-escaped",
    "typed-verification-cards-readable-safe",
    "overview-state-tally-counts-every-project-once",
    "distinct-mission-readings-stay-distinct",
    "zero-established-only-over-complete-coverage",
    "coverage-names-every-excluded-selection",
    "validation-precedes-any-display-bound",
    "truncation-order-detects-malformed-past-bound",
    "inherited-execution-is-never-valid",
    "prototype-only-arrays-are-never-data",
    "inherited-task-state-never-counted",
]


def _run_group(group: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [node_executable(), "-e", _SCRIPT.replace("__MC__", MC.as_posix()), group],
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.parametrize("group", GROUPS)
def test_mission_record_ingress_group_holds(group: str) -> None:
    """Each adversarial group must hold against the actual modules end to end."""
    proc = _run_group(group)
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, f"group {group} failed (exit {proc.returncode}):\n{out[-4000:]}"
    assert "MISSION QUALITY INGRESS PASSED" in (proc.stdout or ""), out[-4000:]
    match = re.search(r"checks: (\d+), failures: (\d+)", proc.stdout or "")
    assert match, f"summary line missing for {group}:\n{out[-2000:]}"
    checks, failures = (int(g) for g in match.groups())
    assert failures == 0, f"{failures} failing checks in {group}:\n{out[-4000:]}"
    assert checks >= 5, f"group {group} is vacuous: only {checks} checks"


def test_every_declared_group_is_covered_by_the_driver() -> None:
    """The driver's group list and the Node group table must stay the same set."""
    node_groups = set(re.findall(r"^  '([a-z0-9-]+)':", _SCRIPT, re.MULTILINE))
    assert node_groups == set(GROUPS), (sorted(node_groups), sorted(GROUPS))
