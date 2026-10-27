'use strict';
/* Mission Control — independent adversarial oracles against the ACTUAL modules.
 *
 * Run (from tools/tests):  node mission_control_ui_oracles.cjs
 * (pytest drives the same file through tools/tests/test_mission_control_ui.py)
 *
 * These controls are written from the frozen interface contract and documented review
 * findings, NOT from the implementation: every assertion names a rule the UI must hold —
 * deferred REAL fetches may never publish under DEMO, malformed project populations may
 * never be charted as a complete universe, declared synthetic evidence may never enter a
 * current REAL reading, active roles come only from observed active/running assignments with
 * a dateable source, Git ranges come from the observations themselves, and an unobserved
 * series is never a zero series. A failing control exits non-zero with the failing rule.
 */

const path = require('path');
const fs = require('fs');
const MC = path.join(__dirname, '..', 'mission_control');

/* ------------------------------------------------------------- runner fragment -------
 * The verdict fragment is defined BEFORE the product modules load, because the observed
 * red lived exactly here (docs/ACCEPTANCE-RUNNER-COUNTEREXAMPLE.json): the runner waited
 * only native Promise microtasks, printed the summary, printed PASSED and exited 0 — and
 * only on the NEXT event-loop turn did the process-level unhandledRejection handler
 * increment `failures` and print FAIL, too late to change the verdict or the exit status.
 * A microtask-only flush can never observe that notification: Node emits
 * unhandledRejection AFTER the microtask queue drains, and the runner's own continuation
 * after the flush is itself a microtask in that queue. The verdict boundary below
 * therefore yields REAL event-loop turns (check phase, then timers phase) after the
 * microtask flush — a bounded, fixed number of turns: no wall-clock sleeps, no waiting
 * forever — and both process-level failure channels also force the exit status nonzero,
 * so a rejection can no longer be accounted "too late" in any direction. */

let failures = 0;
let checks = 0;
function ok(cond, rule) {
  checks++;
  if (cond) return true;
  failures++;
  console.error('FAIL: ' + rule);
  return false;
}
function eq(a, b, rule) { return ok(a === b, rule + ' (expected ' + JSON.stringify(b) + ', got ' + JSON.stringify(a) + ')'); }
function includes(hay, needle, rule) { return ok(typeof hay === 'string' && hay.includes(needle), rule + ' — missing "' + needle + '"'); }
function excludes(hay, needle, rule) { return ok(typeof hay === 'string' && !hay.includes(needle), rule + ' — must NOT contain "' + needle + '"'); }

/* Microtasks alone are NOT a completion boundary — the turn is. Each pass drains the
   microtask queue and then yields one real check-phase turn and one real timers-phase
   turn, which is where pending unhandledRejection work is delivered. */
const flushMicrotasks = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
const checkPhaseTurn = () => new Promise((resolve) => setImmediate(resolve));
const timersPhaseTurn = () => new Promise((resolve) => setTimeout(resolve, 0));
const SETTLE_TURNS = 3; /* bounded and deterministic: rejection work lands in the first turn */
async function settleBoundaryWork(turns) {
  for (let i = 0; i < turns; i++) {
    await flushMicrotasks();
    await checkPhaseTurn();   /* a real turn: pending rejections are accounted here */
    await timersPhaseTurn();  /* and once more through the timers phase */
  }
  await flushMicrotasks();
}

/* Both process-level failure channels are recorded AND fail the exit status, so a
   rejection that lands however late can never leave a false exit 0 behind it. */
process.on('unhandledRejection', (reason) => {
  failures++;
  process.exitCode = 1;
  console.error('FAIL: a control left an unhandled rejection: ' +
    (reason && reason.message ? reason.message : String(reason)));
});
process.on('uncaughtException', (err) => {
  failures++;
  process.exitCode = 1;
  console.error('FAIL: a control left an uncaught exception: ' +
    (err && err.message ? err.message : String(err)));
  process.exit(1); /* an uncaught exception has no recoverable continuation — fail closed now */
});

const CONTROLS = [];
const control = (fn) => CONTROLS.push(fn);

/* THE verdict path — one summary line, one verdict line, exit 0 only when failures is 0
   AFTER the boundary has settled. This single fragment serves the full suite at the
   bottom of the file and the isolated self-test below, so the regression exercises the
   real runner, not a copy of it. */
async function runSuite(suiteControls, verdict) {
  verdict = verdict || 'MISSION CONTROL ORACLES';
  for (const run of suiteControls) {
    try { await run(); }
    catch (e) {
      failures++;
      console.error('FAIL: the control crashed: ' + (e && e.message ? e.message : e));
    }
  }
  await settleBoundaryWork(SETTLE_TURNS); /* uncaught/rejected control work is accounted first … */
  console.log('checks: ' + checks + ', failures: ' + failures);
  if (failures) { console.error(verdict + ' FAILED'); process.exit(1); }
  console.log(verdict + ' PASSED');       /* … and only then may success be printed */
}

/* ------------------------------------------------ isolated runner-fragment self-test --
 * MC_ORACLE_SELF_TEST=late-rejection re-executes the counterexample against the REAL
 * fragment above with a single rejected-promise control — no product modules, no stubs.
 * MC_ORACLE_SELF_TEST=clean runs one accounted control through the same fragment, so a
 * red fragment run is never vacuously red. */
const SELF_TEST = process.env.MC_ORACLE_SELF_TEST || null;
if (SELF_TEST) {
  const suites = {
    clean: [async function cleanControl() { ok(true, 'the fragment runs its controls to the boundary'); }],
    'late-rejection': [async function syntheticLateRejectionControl() {
      /* Exactly the counterexample control: a promise rejected inside a control and left
         unhandled. Nothing product-related is involved or stubbed — only the fragment. */
      Promise.reject(new Error('synthetic late rejection control'));
    }],
  };
  if (!suites[SELF_TEST]) { console.error('unknown MC_ORACLE_SELF_TEST=' + SELF_TEST); process.exit(2); }
  runSuite(suites[SELF_TEST]).catch((err) => {
    console.error('FAIL: the oracle runner itself crashed: ' + (err && err.stack ? err.stack : err));
    process.exit(1);
  });
  return; /* the full product suite below is not part of the isolated fragment run */
}

/* The modules are browser-global IIFEs; in Node they attach to globalThis. */
require(path.join(MC, 'domain.js'));
require(path.join(MC, 'fixture.js'));
require(path.join(MC, 'telemetry.js'));
require(path.join(MC, 'components.js'));
require(path.join(MC, 'pages.js'));
require(path.join(MC, 'app.js')); /* headless: exposes MCApp without starting it */

const D = globalThis.MCDomain;
const C = globalThis.MCComponents;
const P = globalThis.MCPages;
const T = globalThis.MCTelemetry;
const F = globalThis.MCFixture;

/* ------------------------------------------------------------------ fixtures ---------- */

const NOW = Date.parse('2026-10-22T10:00:00+00:00');

function missionEnvelope(over) {
  const t = (id, state, accepted) => ({
    id, title: id, state, accepted: !!accepted,
    execution: { completed: 1, required: 2 }, workers: [], reviews: [], gates: [], dependencies: [],
  });
  return Object.assign({
    availability: 'AVAILABLE', reason: null,
    schema: 'rp-mission-1', scope: 'UI finish', population_id: 'ns-a',
    complete: true, declared_tasks: 4, observed_tasks: 4, accepted_tasks: 2, acceptance_measured: true,
    observed_at: '2026-10-22T09:00:00+00:00', freshness: 'FRESH', age_seconds: 600,
    classification: 'private', provenance: 'continuation.evidence.mission',
    capabilities: [
      { id: 'C1', title: 'First', dependencies: [], tasks: [t('T1', 'verified', true), t('T2', 'completed', true)] },
      { id: 'C2', title: 'Second', dependencies: ['C1'], tasks: [t('T3', 'running', false), t('T4', 'queued', false)] },
    ],
    eta: { kind: 'conditional', low_seconds: 1800, high_seconds: 5400, basis: 'remaining declared work' },
  }, over || {});
}
function coordinationEnvelope(over) {
  const a = (id, role, state) => ({ id, role, provider: 'Vendor', model: 'alias', model_version: null, client: 'CLI', route: 'codex', state, task: null });
  return Object.assign({
    availability: 'AVAILABLE', reason: null,
    schema: 'rp-coordination-1', mode: 'delegated economy',
    observed_at: '2026-10-22T09:30:00+00:00', freshness: 'FRESH', age_seconds: 300,
    classification: 'private', provenance: 'continuation.evidence.coordination',
    assignments: [
      a('w1', 'implementation_worker', 'active'),
      a('w2', 'implementation_worker', 'completed'),
      a('c0', 'operational_coordinator', 'running'),
      a('r1', 'independent_reviewer', 'paused'),
      a('t0', 'transport_client', 'standby'),
    ],
    handoffs: [],
  }, over || {});
}
/* Backend-shaped git reading, exactly as tools/mission_control_git.py emits it:
   daily arrays carry only days WITH commits (absent days are zeros inside the observed
   365-day window the observation clock defines); remote may be null independently. */
function gitEnvelope(over) {
  const daily = [
    { date: '2026-10-20', count: 2 }, { date: '2026-10-21', count: 3 }, { date: '2026-10-22', count: 1 },
  ];
  return Object.assign({
    availability: 'AVAILABLE', reason: null,
    observed_at: '2026-10-22T08:00:00+00:00', freshness: 'FRESH', age_seconds: 7200,
    scope: 'repo · main · rolling 365d committed-at UTC', classification: 'private',
    provenance: 'git.readonly',
    local: { daily, total: 6, last_commit: '2026-10-22T07:59:00+00:00', branch: 'main', head: 'aaa1111' },
    remote: null, comparable: false, ahead: null, behind: null,
  }, over || {});
}
function projectRow(id, over) {
  return Object.assign({
    id, name: id === 'xss' ? '<script>alert(1)</script> Project' : 'Project ' + id, tier: 'active',
    state: 'ACTIONABLE_WORK_READY', state_reason: 'declared work is ready', capability: 'C1',
    next_action: 'continue', source_updated_at: '2026-10-22T09:00:00+00:00', freshness: 'FRESH', age_seconds: 600,
    progress: { completed: 2, required: 4, label: 'overview stages' }, eta: null, elapsed_seconds: 3600,
    work: { active: 9, queued: 2, blocked: 0, completed: 1 },
    workers: { availability: 'AVAILABLE', rows: [], counts: { running: 3, queued: 1, blocked: 0, completed: 1, paused: 0, waiting: 0, unknown: 0 } },
    blockers: [], tasks: [], events: [], verification: [], resources: [], warnings: [],
    mission: missionEnvelope(), coordination: coordinationEnvelope(), git: gitEnvelope(),
  }, over || {});
}
function snapshotBody(projects, over) {
  return Object.assign({
    schema: 'rp-live-dashboard-1', observed_at: '2026-10-22T10:00:00+00:00', revision: 'rev-1', warnings: [],
    projects: projects || [projectRow('p1')],
  }, over || {});
}

/* ------------------------------------------------------- fake transport collaborators -- */

class FakeEventSource {
  constructor(url) { this.url = url; this.readyState = 0; this.listeners = {}; FakeEventSource.instances.push(this); }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  close() { this.readyState = 3; this.closed = true; }
  emit(type, ev) { for (const fn of this.listeners[type] || []) fn(ev || { }); }
}
FakeEventSource.CLOSED = 3;
FakeEventSource.instances = [];

function deferredResponse(text) {
  let resolveP, rejectP;
  const promise = new Promise((res, rej) => { resolveP = res; rejectP = rej; });
  return {
    promise,
    deliver: () => resolveP({ ok: true, status: 200, text: () => Promise.resolve(text) }),
    fail: (err) => rejectP(err || new Error('network refused')),
  };
}
/* The controller resolves fetch/text continuations on microtasks; a control must let the
   queue drain before asserting what was published — so every transport control is ASYNC
   and awaits flush() after each delivery. (This microtask flush is for the CONTROLS'
   assertions only; the runner's own verdict boundary is settleBoundaryWork above, which
   additionally yields real event-loop turns so unhandled rejections cannot arrive after
   the verdict.) */
const flush = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
/* One deferred answer per fetch CALL: a real transport answers each request, so the one
   fetch a controller generation issues is driven per invocation — a retired generation's
   late answer can then arrive beside the current generation's own instead of several
   generations aliasing the same pending promise. */
function sequencedFetch(frames) {
  const answers = frames.map((text) => deferredResponse(text));
  let calls = 0;
  const fetch = () => answers[Math.min(calls++, answers.length - 1)].promise;
  fetch.answer = (i) => answers[i];
  return fetch;
}
function fakeTimers() {
  const pending = [];
  return {
    setTimeout: (fn, ms) => { pending.push({ fn, ms }); return pending.length; },
    clearTimeout: (id) => { if (pending[id - 1]) pending[id - 1].fired = true; },
    runNext: () => { const next = pending.find((t) => !t.fired && !t.done); if (next) { next.done = true; next.fn(); return true; } return false; },
  };
}
function makeController(opts) {
  const seen = { snapshots: [], transports: [], quality: [] };
  const controller = T.create(Object.assign({
    fetch: () => { throw new Error('fetch must not be called by this control'); },
    eventSource: class { constructor() { throw new Error('EventSource must not be opened by this control'); } },
    timers: fakeTimers(),
    now: () => NOW,
    onSnapshot: (s) => seen.snapshots.push(s),
    onTransport: (state, label, detail) => seen.transports.push({ state, label, detail }),
    onQuality: (n) => seen.quality.push(n),
  }, opts || {}));
  return { controller, seen };
}
const frame = (rev, projects) => JSON.stringify(snapshotBody(projects, { revision: rev }));

/* ============================================================ control 1: mode race ---- */

control(async function deferredRealFetchUnderDemo() {
  FakeEventSource.instances = [];
  const realFrame = frame('real-1', [projectRow('real-only-proj')]);
  const deferred = deferredResponse(realFrame);
  const { controller, seen } = makeController({ mode: 'real', fetch: () => deferred.promise });
  controller.start();
  controller.setMode('demo'); /* switch while the REAL fetch is pending */
  deferred.deliver();         /* the stale REAL response resolves NOW, under DEMO */
  await flush();              /* let the retired generation's continuation run and be dropped */

  eq(controller.mode(), 'demo', 'controller reports demo after the switch');
  ok(seen.snapshots.every((s) => s == null || s.projects.every((p) => p.id !== 'real-only-proj')),
    'a deferred REAL response must never publish REAL data under DEMO');
  ok(FakeEventSource.instances.length === 0, 'a deferred REAL response must not open an EventSource under DEMO');
  eq(controller.stats.eventSourcesOpened, 0, 'no stream may be opened by a stale REAL fetch');
  ok(controller.stats.staleCallbacksDropped >= 1, 'the stale REAL continuation is counted as dropped');
  ok(controller.snapshot() != null && controller.snapshot().projects.every((p) => p.id !== 'real-only-proj'),
    'the retained snapshot is the fixture, never the late REAL frame');
  const demoTransports = seen.transports.filter((t) => t.state === 'demo');
  ok(demoTransports.length === 1, 'DEMO transport is announced exactly once');
  excludes(seen.transports.map((t) => t.state).join(','), 'live', 'no live transport may be claimed by a dropped REAL fetch');
  controller.dispose();
});

control(async function outOfOrderResponses() {
  FakeEventSource.instances = [];
  /* one answer per fetch call: the controller only ever has one fetch in flight, and the
     retired generation's late answer no longer aliases the current generation's promise */
  const fetch = sequencedFetch([frame('old-rev', [projectRow('p-old')]), frame('new-rev', [projectRow('p-new')])]);
  const { controller, seen } = makeController({ mode: 'real', fetch, eventSource: FakeEventSource });
  controller.start();         /* generation 1 issues its fetch */
  await flush();              /* the fetch is genuinely in flight before the race begins */
  controller.retry();         /* retires generation 1; its in-flight answer becomes late */
  await flush();              /* generation 2 issues its OWN fetch */
  fetch.answer(0).deliver();  /* generation 1's answer arrives out of order */
  await flush();
  ok(seen.snapshots.every((s) => !s || !s.projects.some((p) => p.id === 'p-old')),
    'an out-of-order response from a retired generation publishes nothing');
  ok(controller.stats.staleCallbacksDropped >= 1, 'out-of-order responses are dropped, not merged');
  fetch.answer(1).deliver();  /* the CURRENT generation's own answer is still accepted */
  await flush();
  ok(seen.snapshots.some((s) => s && s.projects.some((p) => p.id === 'p-new')),
    'the current generation\'s own response still publishes — the fence drops generations, not data');
  controller.dispose();
});

control(async function disposeStartRetryLifecycle() {
  FakeEventSource.instances = [];
  /* ONE controller through the whole lifecycle: dispose/start cycles are generations of
     the SAME controller, not extra parallel controllers the harness spun up beside it. */
  const fetch = sequencedFetch([frame('r1'), frame('r2')]);
  const { controller, seen } = makeController({ mode: 'real', fetch, eventSource: FakeEventSource });
  controller.start();
  await flush();              /* generation 1's fetch is genuinely in flight now */
  controller.dispose();
  fetch.answer(0).deliver();  /* its answer arrives after dispose */
  await flush();
  ok(seen.snapshots.length === 0, 'a response delivered after dispose publishes nothing');
  controller.start();         /* start() mints a fresh generation of the same controller */
  fetch.answer(1).deliver();
  await flush();
  ok(controller.stats.fetches >= 2, 'start() after dispose performs its own fetch');
  ok(seen.snapshots.some((s) => s && s.revision === 'r2'), 'the restarted controller accepts its own frame');
  eq(controller.stats.eventSourcesOpened, 1, 'the restarted controller holds exactly one stream');
  const es = FakeEventSource.instances[FakeEventSource.instances.length - 1];
  ok(es && !es.closed, 'the live stream of the current generation stays open');
  controller.dispose();
  ok(es.closed, 'dispose closes the one stream');
  es.emit('snapshot', { data: frame('r3') });
  eq(seen.snapshots.filter((s) => s && s.revision === 'r3').length, 0,
    'a closed stream\'s late frame is refused');
});

control(async function oneSubscriptionAcrossFramesAndSwitches() {
  FakeEventSource.instances = [];
  const fetch = sequencedFetch([frame('r1'), frame('r9')]);
  const timers = fakeTimers();
  const { controller } = makeController({ mode: 'real', fetch, eventSource: FakeEventSource, timers });
  controller.start();
  fetch.answer(0).deliver();
  await flush();
  const es = FakeEventSource.instances[0];
  ok(es && !es.closed, 'exactly one stream after connect');
  for (let i = 2; i <= 6; i++) es.emit('snapshot', { data: frame('r' + i) });
  eq(controller.stats.eventSourcesOpened, 1, 'many SSE frames never open a second subscription');
  eq(controller.stats.framesAccepted, 6, 'every valid frame is accepted (1 HTTP + 5 events)');
  controller.setMode('demo');
  ok(es.closed, 'a mode switch closes the old stream');
  eq(controller.stats.eventSourcesOpened, 1, 'DEMO opens no stream');
  controller.setMode('real');
  fetch.answer(1).deliver();  /* the new generation fetches through the same collaborator */
  await flush();
  ok(controller.stats.fetches >= 2, 'switching back to REAL performs its own fetch');
  eq(controller.stats.eventSourcesOpened, 2, 'the new REAL generation opens exactly one new stream');
  const es4 = FakeEventSource.instances[FakeEventSource.instances.length - 1];
  ok(es4 && !es4.closed, 'the new REAL generation has exactly one open stream');
  ok(FakeEventSource.instances.filter((x) => !x.closed).length === 1, 'at most one open EventSource exists at any moment');
  controller.dispose();
});

control(async function repeatedModeSwitchesWithPendingFetches() {
  FakeEventSource.instances = [];
  const pending = [deferredResponse(frame('a')), deferredResponse(frame('b')), deferredResponse(frame('c'))];
  let calls = 0;
  const { controller, seen } = makeController({
    mode: 'real',
    fetch: () => pending[Math.min(calls++, pending.length - 1)].promise,
    eventSource: FakeEventSource,
  });
  controller.start();
  await flush();              /* REAL generation 1's fetch ('a') is in flight */
  controller.setMode('demo');
  controller.setMode('real');
  await flush();              /* REAL generation 3's fetch ('b') is in flight too */
  controller.setMode('demo');
  pending.forEach((p) => p.deliver());
  await flush();              /* every retired generation's continuation resolves and dies */
  eq(controller.mode(), 'demo', 'final mode after repeated switches is DEMO');
  ok(seen.snapshots.every((s) => !s || !['a', 'b', 'c'].includes(s.revision)),
    'no frame from any retired REAL generation is published across repeated switches');
  ok(controller.snapshot() && !['a', 'b', 'c'].includes(controller.snapshot().revision),
    'the retained snapshot is the fixture, never a retired REAL frame');
  ok(FakeEventSource.instances.every((x) => x.closed), 'every stream any retired generation opened is closed');
  controller.dispose();
});

control(async function demoNeverTouchesNetwork() {
  FakeEventSource.instances = [];
  const { controller, seen } = makeController({ mode: 'demo' });
  controller.start();
  await flush();
  eq(controller.stats.fetches, 0, 'DEMO performs no fetch');
  eq(controller.stats.eventSourcesOpened, 0, 'DEMO opens no EventSource');
  ok(seen.snapshots.some((s) => s && s.projects.length > 0), 'DEMO renders its frozen fixture through the same validation path');
  eq(seen.transports[seen.transports.length - 1] && seen.transports[seen.transports.length - 1].state, 'demo', 'DEMO transport state is demo');
  controller.dispose();
});

control(async function aFailedFetchIsOfflineNeverSilentAndRetries() {
  FakeEventSource.instances = [];
  const fetch = sequencedFetch([null, frame('back')]); /* the first answer is a rejection */
  const { controller, seen } = makeController({ mode: 'real', fetch, eventSource: FakeEventSource });
  controller.start();
  fetch.answer(0).fail(new Error('connection refused'));
  await flush();              /* the rejection must be consumed by the controller itself */
  eq(seen.snapshots.length, 0, 'a failed REAL fetch publishes nothing');
  ok(controller.snapshot() == null, 'no snapshot is retained from a refused fetch');
  ok(seen.transports.some((t) => t.state === 'offline'),
    'a failed fetch reports offline, never a silent success');
  controller.retry();         /* retry mints a fresh generation through the same controller */
  fetch.answer(1).deliver();
  await flush();
  ok(seen.snapshots.some((s) => s && s.revision === 'back'), 'retry recovers on the next generation');
  controller.dispose();
});

/* ============================ control: the verdict boundary (counterexample regression) */

control(async function aLateUnhandledRejectionCannotPassTheVerdict() {
  /* Regression against docs/ACCEPTANCE-RUNNER-COUNTEREXAMPLE.json. The observed red was
     this file's own runner fragment: microtask-only waiting, PASSED + exit 0, and the
     unhandledRejection FAIL printed one event-loop turn too late. The counterexample is
     re-executed here against the REAL fragment in an isolated Node child — one
     rejected-promise control, no product stubs — and must now fail closed: nonzero exit,
     no PASSED, the rejection accounted in the one summary. The clean run through the
     SAME fragment proves the negative case is not vacuous: one summary, one PASSED, 0. */
  const { execFile } = require('child_process');
  const runFragment = (mode) => new Promise((resolve) => {
    execFile(process.execPath, [__filename], {
      timeout: 30000, /* bounded: a fragment run never waits forever */
      env: Object.assign({}, process.env, { MC_ORACLE_SELF_TEST: mode }),
    }, (error, stdout, stderr) => resolve({
      error, stdout: String(stdout || ''), stderr: String(stderr || ''),
    }));
  });
  const exitOf = (r) => (!r.error ? 0 : (typeof r.error.code === 'number' ? r.error.code : 'killed'));
  const oneSummary = (s) => (String(s).match(/checks: \d+, failures: \d+/g) || []).length;

  const late = await runFragment('late-rejection');
  ok(exitOf(late) !== 0, 'a late unhandled rejection exits nonzero, never 0 (observed exit ' + exitOf(late) + ')');
  excludes(late.stdout, 'PASSED', 'a late unhandled rejection never prints PASSED');
  excludes(late.stdout, 'checks: 0, failures: 0', 'the counterexample summary (failures 0) can no longer be printed');
  includes(late.stderr, 'synthetic late rejection control', 'the late rejection is reported, never suppressed');
  includes(late.stderr, 'MISSION CONTROL ORACLES FAILED', 'the rejected control\'s verdict is FAILED');
  eq(oneSummary(late.stdout), 1, 'exactly one summary line is printed for the rejected run');
  const counted = /failures: (\d+)/.exec(late.stdout);
  ok(!!counted && parseInt(counted[1], 10) >= 1, 'the rejected run\'s summary counts the rejection as a failure');

  const clean = await runFragment('clean');
  eq(exitOf(clean), 0, 'the same fragment with no rejection exits 0 — the negative case is not vacuous');
  eq(oneSummary(clean.stdout), 1, 'a successful run prints exactly one summary');
  eq((String(clean.stdout).match(/MISSION CONTROL ORACLES PASSED/g) || []).length, 1, 'a successful run prints exactly one PASSED');
  excludes(clean.stderr, 'FAIL', 'a clean fragment run prints no FAIL');
});

/* ================================================ control 2: partial populations ----- */

(function malformedRowsNeverChartACompleteUniverse() {
  const v = D.validateSnapshot(snapshotBody([projectRow('ok1'), null]), NOW);
  ok(v.ok, 'a snapshot with one valid and one unreadable row is still a snapshot');
  eq(v.snapshot.populationComplete, false, 'an unreadable project row marks the population PARTIAL');
  eq(v.snapshot.droppedProjects, 1, 'the dropped row is counted, not silently skipped');
  const ma = D.missionAcceptance(v.snapshot.projects, { populationPartial: !v.snapshot.populationComplete, dropped: v.snapshot.droppedProjects });
  eq(ma.known, false, 'no global acceptance over a partial project universe');
  includes(ma.reason, 'partial', 'the refusal names the partial population');
  const page = P.overview({ snapshot: v.snapshot, mode: 'real', prefs: D.validatePrefs(null), state: { query: '', gitScope: 'all' }, project: v.snapshot.projects[0] });
  includes(page, 'Mission acceptance unmeasured', 'overview refuses the global ring for a partial universe');
  ok(!/"[0-9]+ of [0-9]+; [0-9]+ percent"/.test(page) || !page.includes('Mission task acceptance — '), 'no measured global percentage is drawn');
})();

/* Presentation claims stay tied to the validated REAL readings. */
(function overviewWorkCountsNameTheirReportingProjects() {
  const v = D.validateSnapshot(snapshotBody([
    projectRow('reported', { name: 'Reported project', work: { active: 0, queued: 0, blocked: 2, completed: 0 } }),
    projectRow('missing', { name: 'Missing project', work: { active: null, queued: null, blocked: null, completed: null } }),
    null,
  ]), NOW);
  ok(v.ok, 'the scoped work fixture validates');
  const page = P.overview({ snapshot: v.snapshot, mode: 'real', prefs: D.validatePrefs(null), state: {}, project: v.snapshot.projects[0] });
  includes(page, '0 running · 0 queued · 2 blocked — across 1 of 2 projects that report work', 'counts disclose the reporting subset');
  includes(page, 'work not reported: Missing project', 'unknown project is named instead of counted as zero');
  includes(page, '<h2>UNKNOWN</h2>', 'the incomplete global population stays UNKNOWN');
})();

(function duplicateProjectIdsStayPartial() {
  const v = D.validateSnapshot(snapshotBody([projectRow('dup'), projectRow('dup')]), NOW);
  ok(v.ok, 'a duplicate id does not destroy the whole snapshot');
  eq(v.snapshot.populationComplete, false, 'a duplicate id marks the population PARTIAL');
  eq(D.missionAcceptance(v.snapshot.projects, { populationPartial: !v.snapshot.populationComplete, dropped: v.snapshot.droppedProjects }).known, false,
    'duplicates refuse the global aggregate');
})();

(function overLimitRowsRefused() {
  const many = [];
  for (let i = 0; i < D.LIMITS.projects + 1; i++) many.push(projectRow('p' + i));
  const v = D.validateSnapshot(snapshotBody(many), NOW);
  eq(v.ok, false, 'a project population over the reader bound is refused, not truncated');
  includes(v.reason, 'too many', 'the over-bound refusal names the bound');
})();

(function globalScopeRequiresCompleteComparablePopulations() {
  const two = D.validateSnapshot(snapshotBody([projectRow('a'), projectRow('b')]), NOW).snapshot;
  const ma = D.missionAcceptance(two.projects, { populationPartial: false, dropped: 0 });
  ok(ma.known, 'two complete matching populations aggregate');
  eq(ma.accepted, 4, 'accepted counts both populations (2+2)');
  eq(ma.declared, 8, 'declared counts both populations without double counting');
  const otherNs = D.validateSnapshot(snapshotBody([projectRow('a'), projectRow('b', { mission: missionEnvelope({ population_id: 'ns-b' }) })]), NOW).snapshot;
  eq(D.missionAcceptance(otherNs.projects, { populationPartial: false, dropped: 0 }).known, false,
    'different population namespaces never merge into one percentage');
  const incomplete = D.validateSnapshot(snapshotBody([projectRow('a'), projectRow('b', { mission: missionEnvelope({ declared_tasks: 5 }) })]), NOW).snapshot;
  eq(D.missionAcceptance(incomplete.projects, { populationPartial: false, dropped: 0 }).known, false,
    'a declared/observed mismatch refuses the global aggregate');
})();

/* ============================================ control 3: backend envelope authority -- */

(function refusedAndPartialEnvelopes() {
  const refused = D.validateMission(missionEnvelope({ availability: 'REFUSED', reason: 'the owning record refused projection' }), NOW);
  eq(refused.availability, 'REFUSED', 'a REFUSED envelope stays REFUSED');
  includes(String(refused.reason), 'refused', 'the envelope\'s own reason is surfaced');
  const snapR = D.validateSnapshot(snapshotBody([projectRow('p', { mission: missionEnvelope({ availability: 'REFUSED', reason: 'refused by source' }) })]), NOW).snapshot;
  eq(D.projectMission(snapR.projects[0]).known, false, 'a REFUSED mission yields no measured acceptance');

  const partial = D.validateMission(missionEnvelope({ availability: 'PARTIAL', reason: 'a population bound truncated the reading' }), NOW);
  eq(partial.availability, 'PARTIAL', 'a PARTIAL envelope stays PARTIAL');
  const snapP = D.validateSnapshot(snapshotBody([projectRow('p', { mission: missionEnvelope({ availability: 'PARTIAL', reason: 'bound truncated' }) })]), NOW).snapshot;
  eq(D.projectMission(snapP.projects[0]).known, false, 'a degraded PARTIAL population never yields a percentage');
  eq(D.missionAcceptance(snapP.projects, { populationPartial: false, dropped: 0 }).known, false, 'PARTIAL missions refuse the global aggregate');
})();

(function declaredSyntheticNeverEntersReal() {
  const demoMission = D.validateMission(missionEnvelope({ classification: 'DEMO' }), NOW);
  ok(demoMission.availability !== 'AVAILABLE' && demoMission.availability !== 'PARTIAL', 'a DEMO-classified mission is not an available REAL reading');
  includes(String(demoMission.reason), 'synthetic', 'the refusal names the synthetic classification');
  const demoCoord = D.validateCoordination(coordinationEnvelope({ classification: 'DEMO' }), NOW);
  ok(demoCoord.availability !== 'AVAILABLE', 'a DEMO-classified coordination is not an available REAL reading');
  const demoGit = D.validateGit(gitEnvelope({ classification: 'DEMO' }), NOW);
  ok(demoGit.availability !== 'AVAILABLE', 'a DEMO-classified git observation is not an available REAL reading');

  const snap = D.validateSnapshot(snapshotBody([projectRow('p', {
    mission: missionEnvelope({ classification: 'DEMO' }),
    coordination: coordinationEnvelope({ classification: 'DEMO' }),
    git: gitEnvelope({ classification: 'DEMO' }),
  })]), NOW).snapshot;
  const pm = D.projectMission(snap.projects[0]);
  eq(pm.known, false, 'declared synthetic mission data draws no REAL acceptance percentage');
  eq(D.missionAcceptance(snap.projects, { populationPartial: false, dropped: 0 }).known, false, 'synthetic missions refuse the global aggregate');
  const gitPage = P.gitPage({ snapshot: snap, mode: 'real', prefs: D.validatePrefs(null), state: { gitScope: 'all' }, project: snap.projects[0] });
  includes(gitPage, 'Git telemetry unavailable', 'declared synthetic git data renders unavailable in REAL, never a chart');
  excludes(gitPage, 'data-heatmap-day', 'no heatmap cells are drawn from declared synthetic data');
})();

(function invalidAndFutureMoments() {
  const bad = D.validateMission(missionEnvelope({ observed_at: 'not-a-timestamp' }), NOW);
  eq(bad.availability, 'UNAVAILABLE', 'an invalid observed_at refuses the mission reading');
  const future = D.validateMission(missionEnvelope({ observed_at: '2999-01-01T00:00:00+00:00' }), NOW);
  ok(future.availability !== 'AVAILABLE' || future.mission.freshness === 'UNKNOWN', 'a future observation is never a fresh current reading');
  if (future.availability === 'AVAILABLE') {
    const snap = D.validateSnapshot(snapshotBody([projectRow('p', { mission: missionEnvelope({ observed_at: '2999-01-01T00:00:00+00:00' }) })]), NOW).snapshot;
    eq(D.projectMission(snap.projects[0]).known, false, 'an undateable (future) mission moment draws no measured acceptance');
  }
  const badGit = D.validateGit(gitEnvelope({ observed_at: 'nope' }), NOW);
  eq(badGit.availability, 'UNAVAILABLE', 'an invalid git observed_at refuses the git reading');
})();

(function staleStaysHistoricalNotCurrent() {
  const snap = D.validateSnapshot(snapshotBody([projectRow('p', {
    freshness: 'FRESH', age_seconds: 5, /* a FRESH continuation row… */
    mission: missionEnvelope({ freshness: 'STALE', observed_at: '2026-09-01T00:00:00+00:00' }), /* …cannot make a stale mission current */
  })]), NOW).snapshot;
  const pm = D.projectMission(snap.projects[0]);
  ok(pm.known, 'a STALE but complete population stays measurable');
  eq(pm.historical, true, 'a STALE mission is flagged explicitly historical');
  const ma = D.missionAcceptance(snap.projects, { populationPartial: false, dropped: 0 });
  ok(ma.known && ma.historical, 'a global aggregate over a stale population is explicitly historical');
  includes(String(ma.note || ''), 'historical', 'the aggregate says it is not current worker activity');
})();

/* ============================================== control 4: active role distribution -- */

(function activeRolesComeFromObservedActiveAssignments() {
  const snap = D.validateSnapshot(snapshotBody([projectRow('p')]), NOW).snapshot;
  const rr = D.roleReadings(snap.projects[0]);
  ok(rr.rolesAvailable, 'a fresh explicit coordination contract makes roles available');
  const byRole = Object.fromEntries(rr.byRole.map((r) => [r.role, r]));
  eq(byRole.implementation_worker.active, 1, 'only the assignment declaring an active state counts as active');
  eq(byRole.implementation_worker.total, 2, 'the completed assignment stays declared but is not active');
  eq(byRole.operational_coordinator.active, 1, 'a running coordinator is active');
  eq(byRole.independent_reviewer.active, 0, 'a paused reviewer is not active');
  eq(byRole.transport_client.active, 0, 'a standby transport client is not active');
  eq(rr.activeTotal, 2, 'the active total counts observed active/running assignments only');
  ok(rr.activeTotal !== snap.projects[0].work.active, '`work` counts are never the role distribution');
  includes(P.coordination({ snapshot: snap, mode: 'real', prefs: D.validatePrefs(null), state: {}, project: snap.projects[0] }), 'active', 'the coordination view shows the active distribution');

  const stale = D.validateSnapshot(snapshotBody([projectRow('p', { coordination: coordinationEnvelope({ freshness: 'STALE', observed_at: '2026-08-01T00:00:00+00:00' }) })]), NOW).snapshot;
  const rrStale = D.roleReadings(stale.projects[0]);
  eq(rrStale.activeKnown, false, 'a STALE coordination source does not ground current activity');
  eq(rrStale.activeTotal, null, 'no active total is claimed from a stale source');
  eq(rrStale.historical, true, 'a stale coordination reading is labelled historical');

  const unknown = D.validateSnapshot(snapshotBody([projectRow('p', { coordination: coordinationEnvelope({ observed_at: '2999-01-01T00:00:00+00:00' }) })]), NOW).snapshot;
  const rrUnknown = D.roleReadings(unknown.projects[0]);
  eq(rrUnknown.activeKnown, false, 'an undateable coordination source leaves active unobserved');
  eq(rrUnknown.activeTotal, null, 'unknown never silently becomes zero active');

  const none = D.validateSnapshot(snapshotBody([projectRow('p', { coordination: null })]), NOW).snapshot;
  const rrNone = D.roleReadings(none.projects[0]);
  eq(rrNone.rolesAvailable, false, 'missing explicit roles stay unobserved');
  includes(rrNone.rolesReason, 'unobserved', 'the missing-role reason is explicit');
})();

/* ============================================== control 5: git from observations ----- */

(function rangesAndLabelsComeFromObservations() {
  const old = gitEnvelope({ observed_at: '2024-03-15T12:00:00+00:00' });
  const v = D.validateGit(old, NOW);
  eq(v.availability, 'AVAILABLE', 'an older but valid git observation is available');
  const snap = D.validateSnapshot(snapshotBody([projectRow('p', { git: old })]), NOW).snapshot;
  const page = P.gitPage({ snapshot: snap, mode: 'real', prefs: D.validatePrefs(null), state: { gitScope: 'all' }, project: snap.projects[0] });
  includes(page, '2024-03-15', 'the REAL range ends on the OBSERVED date');
  excludes(page, '2025-10-22', 'no hardcoded 2025 demo start');
  excludes(page, '2026-10-21', 'no hardcoded 2026 demo end');
  const labels = C.monthLabels('2023-03-16', '2024-03-15');
  eq(JSON.stringify(labels), JSON.stringify(['Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec', 'Jan', 'Feb', 'Mar']),
    'month labels derive from the observed range');
  const strip = C.gitStrip('local', v.git.local.daily, '2024-03-15');
  includes(strip, '2024-03-15', 'the last-35-day strip ends on the observed date');
  excludes(strip, '2026-', 'the strip never shows hardcoded 2026 demo days');
})();

(function backendShapedDailyArraysFlow() {
  const v = D.validateGit(gitEnvelope(), NOW);
  eq(v.availability, 'AVAILABLE', 'the backend envelope shape is accepted');
  eq(v.git.local.daily['2026-10-21'], 3, 'daily arrays become per-day counts');
  eq(v.git.ahead, null, 'ahead stays null without a comparable remote');
  eq(v.git.behind, null, 'behind stays null without a comparable remote');
  includes(v.git.remoteReason, 'not a zero count', 'a missing remote is unavailable, not zero');
  const withRemote = D.validateGit(gitEnvelope({
    comparable: true, ahead: 3, behind: 1,
    remote: { daily: [{ date: '2026-10-21', count: 4 }], total: 4, last_commit: 'x', branch: 'main', head: 'bbb2222' },
  }), NOW);
  eq(withRemote.git.ahead, 3, 'ahead reads only from a comparable ref pair');
  const notComparable = D.validateGit(gitEnvelope({ comparable: false, ahead: 9, remote: { daily: [], total: 0, last_commit: 'x', branch: 'main', head: 'h' } }), NOW);
  eq(notComparable.git.ahead, null, 'a non-comparable ref pair yields no ahead count — never total subtraction');
})();

(function unobservedSeriesIsNeverZero() {
  const noDaily = D.validateSnapshot(snapshotBody([projectRow('p', { git: gitEnvelope({ local: { daily: null, total: null, last_commit: 'x', branch: 'main', head: 'h' } }) })]), NOW).snapshot;
  const page = P.gitPage({ snapshot: noDaily, mode: 'real', prefs: D.validatePrefs(null), state: { gitScope: 'all' }, project: noDaily.projects[0] });
  includes(page, 'Local daily counts unavailable', 'a missing daily series renders unavailable');
  excludes(page, 'data-heatmap-day', 'no heatmap cells are fabricated for an unobserved series');
  const mini = ((c) => P.overview(c).toString())({ snapshot: noDaily, mode: 'real', prefs: D.validatePrefs(null), state: {}, project: noDaily.projects[0] });
  includes(mini, '—', 'the remote total is an em dash when unobserved');

  const noRemote = D.validateSnapshot(snapshotBody([projectRow('p')]), NOW).snapshot;
  const pageNoRemote = P.gitPage({ snapshot: noRemote, mode: 'real', prefs: D.validatePrefs(null), state: { gitScope: 'all' }, project: noRemote.projects[0] });
  includes(pageNoRemote, 'No comparable remote observed', 'a missing remote renders unavailable, never a zero heatmap');
})();

(function subsetScopeIsDisclosed() {
  const snap = D.validateSnapshot(snapshotBody([projectRow('with-git'), projectRow('no-git', { git: null })]), NOW).snapshot;
  const page = P.gitPage({ snapshot: snap, mode: 'real', prefs: D.validatePrefs(null), state: { gitScope: 'all' }, project: snap.projects[0] });
  includes(page, '1 of the 2', 'an aggregate over a subset of attached repos discloses the subset');
  includes(page, 'never presented as the full selected scope', 'the disclosure states it is not the full scope');
  const overview = P.overview({ snapshot: snap, mode: 'real', prefs: D.validatePrefs(null), state: {}, project: snap.projects[0] });
  includes(overview, '1 of 2', 'the overview git summary discloses its subset too');
})();

(function localWithRemoteIndependentlyUnavailable() {
  const snap = D.validateSnapshot(snapshotBody([projectRow('p', { git: gitEnvelope({ availability: 'PARTIAL', reason: 'the remote comparison could not be computed' }) })]), NOW).snapshot;
  const page = P.gitPage({ snapshot: snap, mode: 'real', prefs: D.validatePrefs(null), state: { gitScope: 'all' }, project: snap.projects[0] });
  includes(page, 'data-heatmap-day', 'PARTIAL local observations still draw the LOCAL heatmap');
  includes(page, 'No comparable remote observed', 'the independently unavailable remote renders unavailable');
})();

/* ==================================== navigation + rendering contracts (both modes) -- */

(function navigationAndPages() {
  for (const [id] of P.NAV) ok(!!P.PAGE_NAMES[id], 'every navigation entry names a real page: ' + id);
  for (const extra of ['projectgit']) ok(!!P.PAGE_NAMES[extra], 'drill-down page exists: ' + extra);

  const real = D.validateSnapshot(snapshotBody([projectRow('xss')]), NOW).snapshot;
  const ctxReal = { snapshot: real, mode: 'real', prefs: D.validatePrefs(null), state: { query: '', gitScope: 'all', cap: 'C1' }, project: real.projects[0] };
  const demoSnap = D.validateSnapshot(F.snapshot(), NOW).snapshot;
  const ctxDemo = { snapshot: demoSnap, mode: 'demo', prefs: D.validatePrefs(null), state: { query: '', gitScope: 'all' }, project: demoSnap.projects[0] };
  const renderers = ['overview', 'projects', 'project', 'execution', 'quality', 'activity', 'capacity', 'decisions', 'gitPage', 'coordination', 'settings'];
  for (const name of renderers) {
    for (const [label, ctx] of [['REAL', ctxReal], ['DEMO', ctxDemo]]) {
      let html = '';
      try { html = String(P[name](ctx, name === 'gitPage' ? true : undefined)); } catch (e) {
        ok(false, name + ' renders in ' + label + ' mode (threw: ' + (e && e.message) + ')');
        continue;
      }
      ok(html.length > 40, name + ' renders content in ' + label + ' mode');
      excludes(html, '<script>alert(1)</script>', name + ' escapes untrusted text in ' + label + ' mode');
    }
  }
  const nav = ['project', 'execution', 'projectgit', 'coordination'];
  for (const n of nav) includes(String(P.projectCard(ctxReal, real.projects[0])), 'data-page', 'project cards navigate');
})();

(function preferencesAreAllowlistedOnly() {
  const clean = D.validatePrefs({ tone: 'graphite', tz: 'UTC', mode: 'demo', authority: 'worker', bogus: 'x' });
  eq(clean.tone, 'graphite', 'allowlisted appearance values persist');
  eq(clean.tz, 'UTC', 'allowlisted display timezone persists');
  ok(!('mode' in clean) && !('authority' in clean) && !('bogus' in clean), 'mode/authority/unknown keys are never persisted preferences');
  eq(D.validatePrefs(null).tz, 'System', 'defaults apply when storage is unreadable');
  const tainted = D.validatePrefs({ tone: 'DROP TABLE', rail: 'collapsed<script>' });
  eq(tainted.tone, 'black', 'non-allowlisted values fall back to defaults');
})();

/* ============================= DEMO evaluation context (explicit, same validators) == */

(function demoScenarioMeasuresThroughTheSameContract() {
  const snap = D.validateSnapshot(F.snapshot(), NOW);
  ok(snap.ok, 'the frozen fixture validates through the REAL validation path: ' + (snap.ok ? '' : snap.reason));
  eq(snap.snapshot.populationComplete, true, 'the fixture population is complete (no dropped rows)');
  const ma = D.missionAcceptance(snap.snapshot.projects, { populationPartial: false, dropped: 0 });
  ok(ma.known, 'DEMO mission acceptance is measured, not refused: ' + (ma.known ? '' : ma.reason));
  eq(ma.accepted, 18, 'the approved scenario accepts 18 tasks');
  eq(ma.declared, 36, 'the approved scenario declares 36 tasks');
  eq(ma.percent, 50, 'the approved scenario reads 50%');
  for (const p of snap.snapshot.projects) {
    const pm = D.projectMission(p);
    ok(pm.known, 'each fixture project measures acceptance through the same contract: ' + p.id + ' — ' + (pm.known ? '' : pm.reason));
    if (pm.known) eq(pm.accepted + '/' + pm.declared, { 'consumer-b': '8/12', 'consumer-a': '6/12', 'consumer-e': '4/12' }[p.id], 'project ring numerator/denominator for ' + p.id);
    ok(p.state !== 'BLOCKED_ON_HUMAN' || D.etaReadings(p) !== undefined, 'state vocabulary intact');
    ok(['IN_PROGRESS', 'ACTIONABLE_WORK_READY', 'BLOCKED_ON_HUMAN'].includes(p.state), 'fixture states stay in vocabulary: ' + p.state);
  }
  /* A blocked task must not pause the whole project while other tasks execute. */
  const withBlocked = snap.snapshot.projects.filter((p) => (p.work.blocked || 0) > 0);
  ok(withBlocked.length > 0, 'the scenario still contains declared founder gates');
  ok(withBlocked.every((p) => p.state === 'IN_PROGRESS'),
    'projects with a blocked task but executing/queued work stay IN_PROGRESS — a task blocker is not a project blocker');
  const overview = P.overview({ snapshot: snap.snapshot, mode: 'demo', prefs: D.validatePrefs(null), state: {}, project: snap.snapshot.projects[0] });
  includes(overview, 'Mission tasks accepted · 18/36', 'DEMO overview shows the measured global acceptance');
  excludes(overview, 'Mission acceptance unmeasured', 'DEMO must not render the REAL refusal label');
})();

/* =================================================================================== */

/* Sequential runner: every control is AWAITED so the deferred fetch/text/stream
   continuations of one control have drained before the next one starts, and a control
   that throws or rejects is recorded as a FAILED rule instead of aborting the file
   before the remaining rules can run. The verdict — and the process exit status — is
   printed exactly once by the shared fragment above, AFTER the bounded event-loop
   boundary has accounted any uncaught/rejected control work (the fragment is the same
   code the counterexample regression exercises through MC_ORACLE_SELF_TEST). */
runSuite(CONTROLS, 'MISSION CONTROL ORACLES').catch((err) => {
  console.error('FAIL: the oracle runner itself crashed: ' +
    (err && err.stack ? err.stack : err));
  process.exit(1);
});
