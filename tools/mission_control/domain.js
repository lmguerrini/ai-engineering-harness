'use strict';
/* Mission Control — domain validation and derivation (pure functions).
 *
 * No DOM, no network, no storage, no clock reads: everything here maps untrusted snapshot
 * payloads (rp-live-dashboard-1 + the additive mission/coordination/git contracts) onto
 * honest readings. The vocabulary is the one the frozen interface contract states:
 * unavailable / unknown / partial / stale / invalid / blocked / excluded are distinct words
 * with distinct renderings; a known zero with a valid denominator stays a zero; a missing
 * denominator is never zero and never a percentage; allocation is never quota; worker counts
 * are never roles; a connection is never freshness. Nothing here renders HTML except `esc`,
 * which every renderer must pass untrusted text through.
 */
(function (global) {
  const SCHEMA = 'rp-live-dashboard-1';
  const MAX_EXACT_COUNT = 9007199254740991; /* Number.MAX_SAFE_INTEGER */
  const LIMITS = {
    projects: 64, text: 200, eventText: 200, rows: 64, events: 20, stages: 200,
    workers: 16, resourceRows: 32, windowsPerPool: 8, pools: 16, blockers: 32,
    capabilities: 64, missionTasks: 4096, assignments: 64, handoffs: 64,
    gitDays: 400, gitCommitsPerDay: 100000, snapshotBytes: 8 * 1024 * 1024,
  };
  const TASK_STATES = ['queued', 'running', 'review', 'blocked', 'verified', 'completed', 'paused', 'waiting', 'failed', 'retry', 'unknown'];
  const ACCEPTING_STATES = ['verified', 'completed']; /* acceptance counted only with these */
  const ENVELOPE_AVAILABILITY = ['AVAILABLE', 'PARTIAL', 'REFUSED', 'UNAVAILABLE'];
  const ACTIVE_ASSIGNMENT_STATES = ['active', 'running']; /* observed activity only; completed/paused/standby/unknown are not active */
  const CLOCK_SKEW_MS = 5 * 60 * 1000; /* a moment up to this far ahead is a clock skew, not the future */
  const WORKER_STATES = ['running', 'queued', 'blocked', 'completed', 'paused', 'waiting', 'unknown'];
  const ROLES = ['strategic_meta_coordinator', 'operational_coordinator', 'implementation_worker', 'independent_reviewer', 'transport_client'];
  const WORK_KEYS = ['active', 'queued', 'blocked', 'completed'];
  const FRESHNESS = ['FRESH', 'STALE', 'UNKNOWN', 'UNAVAILABLE'];
  const ROUTE_VOCABULARY = ['codex', 'claude', 'glm', 'vendor_d', 'vendor_g', 'vendor_x', 'kimi', 'qwen'];
  /* 'System' is a DISPLAY selector only: it resolves to the host's own zone at render
     time (systemTimeZone below) and is never written back as a concrete zone. The two
     frozen named zones keep their exact previous behavior. */
  const TIMEZONES = ['System', 'Europe/Rome', 'UTC'];

  /* --- text and number primitives ----------------------------------------- */
  const hasOwn = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  function clampText(value, limit) {
    const single = String(value == null ? '' : value).split(/\s+/).join(' ');
    return single.length <= limit ? single : single.slice(0, limit - 1) + '…';
  }
  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }
  const isCount = (v) => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0 && v <= MAX_EXACT_COUNT;
  const isIntIn = (v, lo, hi) => typeof v === 'number' && Number.isSafeInteger(v) && v >= lo && v <= hi;
  const isFiniteNum = (v) => typeof v === 'number' && Number.isFinite(v);
  function addExact(a, b) { /* exact-range-guarded sum: null when the total leaves 2^53-1 */
    if (a == null || b == null) return null;
    const s = a + b;
    return Number.isSafeInteger(s) && s <= MAX_EXACT_COUNT ? s : null;
  }
  function percentOf(n, d) {
    if (!isCount(n) || !isCount(d) || d <= 0 || n > d) return null;
    return Math.round((n / d) * 100);
  }
  const fmtInt = (n) => (n == null ? '—' : Number(n).toLocaleString('en-US'));
  function fmtSecondsRange(low, high) {
    if (!isFiniteNum(low) || !isFiniteNum(high) || low > high || low < 0) return null;
    const m = (s) => (s >= 5400 ? Math.round(s / 3600 * 10) / 10 + 'h' : s >= 90 ? Math.round(s / 60) + 'm' : Math.round(s) + 's');
    return m(low) + '–' + m(high);
  }

  /* --- additive contracts --------------------------------------------------- */
  /* Backend readers publish validated ENVELOPES: {availability, reason, observed_at,
     freshness, age_seconds, classification, provenance, ...content}. The envelope is the
     authority's own verdict about itself and is honored here before any content is read:
     REFUSED/PARTIAL/UNAVAILABLE keep (or refuse) rows without ever promoting them to a
     measured aggregate, and a declared classification DEMO is synthetic data that never
     enters a current REAL reading. An observation moment that is not a real timestamp, or
     (when a clock is supplied) sits in the future, leaves the reading dateable-UNKNOWN: the
     rows may stay visible, but no percentage is drawn over an undateable population. */
  function parseMoment(text) {
    if (typeof text !== 'string' || !text) return null;
    const t = new Date(text);
    return isNaN(t.getTime()) ? null : t;
  }
  function envelopeGate(raw, label) {
    /* -> null (no envelope verdict to honor) or {availability, reason} to stop with. */
    if (raw == null || typeof raw !== 'object' || Array.isArray(raw)) return null;
    if (raw.availability === 'REFUSED') {
      return { availability: 'REFUSED', reason: clampText(String(raw.reason || label + ' reading was refused by its own source'), 200) };
    }
    if (raw.availability === 'UNAVAILABLE') {
      return { availability: 'UNAVAILABLE', reason: clampText(String(raw.reason || 'the source declares no ' + label + ' reading'), 200) };
    }
    return null;
  }
  function envelopeMeta(raw, nowMs) {
    const meta = {
      classification: raw.classification === 'DEMO' || raw.classification === 'private' ? raw.classification : 'private',
      provenance: typeof raw.provenance === 'string' && raw.provenance.trim() ? clampText(raw.provenance, 120) : null,
      freshness: FRESHNESS.includes(raw.freshness) ? raw.freshness : null,
      ageSeconds: isCount(raw.age_seconds) ? raw.age_seconds : null,
    };
    const moment = parseMoment(raw.observed_at);
    if (meta.freshness === 'UNKNOWN') return meta;      /* the source itself says undateable: honored, never overridden */
    if (!moment) meta.freshness = 'UNKNOWN';            /* an undateable reading never grounds a current one */
    else if (nowMs != null && moment.getTime() - nowMs > CLOCK_SKEW_MS) meta.freshness = 'UNKNOWN'; /* future = undateable */
    else if (meta.freshness == null) meta.freshness = 'FRESH'; /* a bare rp-mission-1/rp-coordination-1 contract (the frozen
                                                              interface shape) carries its own dated moment; a backend envelope
                                                              that states FRESH/STALE explicitly is always honored above this */
    return meta;
  }

  /* mission: validated into {availability, mission?} — every field honest or refused. */
  function validateMission(raw, nowMs) {
    if (raw == null) return { availability: 'UNAVAILABLE', reason: 'no mission contract supplied by this source' };
    if (typeof raw !== 'object' || Array.isArray(raw)) return { availability: 'UNAVAILABLE', reason: 'mission contract is not an object' };
    const gate = envelopeGate(raw, 'mission');
    if (gate) return { availability: gate.availability, reason: gate.reason };
    const meta = envelopeMeta(raw, nowMs);
    if (meta.classification === 'DEMO') {
      /* declared synthetic data never enters a current REAL reading; DEMO mode uses the
         local fixture through this same path and carries no such classification. */
      return { availability: 'SYNTHETIC', reason: 'the source itself classifies this mission evidence DEMO/synthetic; declared synthetic data is never charted as current REAL work', classification: 'DEMO', freshness: meta.freshness };
    }
    if (raw.schema !== 'rp-mission-1') return { availability: 'UNAVAILABLE', reason: 'mission schema ' + clampText(JSON.stringify(String(raw.schema).slice(0, 40)), 60) + ' is not rp-mission-1', classification: meta.classification, freshness: meta.freshness };
    if (typeof raw.observed_at !== 'string' || !raw.observed_at) return { availability: 'UNAVAILABLE', reason: 'mission observation moment missing', classification: meta.classification };
    if (!parseMoment(raw.observed_at)) return { availability: 'UNAVAILABLE', reason: 'mission observed_at is not a valid timestamp, so the population cannot be dated', classification: meta.classification };
    const scope = typeof raw.scope === 'string' && raw.scope.trim() ? clampText(raw.scope, 120) : null;
    const populationId = typeof raw.population_id === 'string' && raw.population_id.trim() ? clampText(raw.population_id, 120) : null;
    if (!populationId) return { availability: 'UNAVAILABLE', reason: 'mission declares no population_id, so no population is comparable' };
    const complete = raw.complete === true;
    const declared = isCount(raw.declared_tasks) ? raw.declared_tasks : null;
    if (!Array.isArray(raw.capabilities) || raw.capabilities.length === 0 || raw.capabilities.length > LIMITS.capabilities) {
      return { availability: 'UNAVAILABLE', reason: 'mission capabilities are missing or out of bounds' };
    }
    const capabilities = [];
    const taskKeys = new Set();
    let taskTotal = 0;
    let broken = 0;
    /* Every row is read field by field as an OWN property of the exact expected type
       BEFORE any normalization: a value merely inherited from a prototype chain (or
       from Object.prototype) is never a declared field, so its row is unreadable and
       counts as broken — never renamed into a placeholder record, never counted. */
    const ownStr = (row, key, limit) => (hasOwn(row, key) && typeof row[key] === 'string' && row[key].trim()
      ? clampText(row[key], limit) : null);
    const ownArr = (row, key) => (hasOwn(row, key) && Array.isArray(row[key]) ? row[key] : null);
    /* Review/gate rows are declared records, not prose: an own non-empty string id AND
       an own non-empty string state each (the state stays verbatim after the clamp —
       a state named like an inherited Object property is a legitimate own value), or
       the row is invalid: array, primitive, null, {}, non-string id, non-string state
       and inherited-only fields are all refused through the broken path. */
    const recordRow = (row) => {
      if (!row || typeof row !== 'object' || Array.isArray(row)) { broken++; return null; }
      const id = ownStr(row, 'id', 40), state = ownStr(row, 'state', 20);
      if (!id || !state) { broken++; return null; }
      return { id, state };
    };
    /* Show bounds bound what a renderer may LIST, never what is validated or counted:
       every declared per-task row is read over its full array first, so a malformed row
       at any index refuses the reading, and a valid row past the bound keeps its count
       and its state — only its list slot is dropped, with the dropped number (and, for
       declared records, the complete state tally) carried on the task so no summary can
       lose rows silently. */
    const SHOW = { records: 8, ids: 8, dependencies: 16 };
    const idRow = (limit) => (row) => (typeof row === 'string' && row.trim() ? clampText(row, limit) : (broken++, null));
    const bounded = (rows, read, keyOf, show) => {
      const shown = [], states = new Map();
      let total = 0;
      for (const row of rows) {
        const value = read(row);
        if (value == null) continue; /* unreadable rows were counted broken by `read` */
        total++;
        const key = keyOf(value);
        states.set(key, (states.get(key) || 0) + 1);
        if (shown.length < show) shown.push(value);
      }
      return { shown, states: [...states.entries()], total, dropped: total - shown.length };
    };
    const rowsOf = (row, key, read, keyOf, show) => {
      const own = ownArr(row, key);
      return own ? bounded(own, read, keyOf, show) : { shown: [], states: [], total: 0, dropped: 0 };
    };
    for (const cap of raw.capabilities) {
      if (!cap || typeof cap !== 'object' || Array.isArray(cap)) { broken++; continue; }
      const capId = ownStr(cap, 'id', 80);
      const title = ownStr(cap, 'title', 120) || (capId || 'capability');
      const capTasks = ownArr(cap, 'tasks');
      const dependencies = ownArr(cap, 'dependencies')
        ? cap.dependencies.filter((d) => typeof d === 'string' && d.trim()).map((d) => clampText(d, 80)) : [];
      if (!capId || !capTasks) { broken++; continue; }
      const tasks = [];
      for (const t of capTasks) {
        if (!t || typeof t !== 'object' || Array.isArray(t)) { broken++; continue; }
        const id = ownStr(t, 'id', 120);
        const state = hasOwn(t, 'state') && typeof t.state === 'string' && TASK_STATES.includes(t.state) ? t.state : null;
        if (!id || !state) { broken++; continue; }
        const key = clampText(raw.population_id, 40) + '·' + id; /* project+task id prevents collisions */
        if (taskKeys.has(key)) return { availability: 'UNAVAILABLE', reason: 'task ' + clampText(id, 40) + ' appears twice in the declared population' };
        taskKeys.add(key);
        taskTotal++;
        if (taskTotal > LIMITS.missionTasks) return { availability: 'UNAVAILABLE', reason: 'declared population exceeds this reader\'s bound' };
        let execution = null;
        const execRaw = hasOwn(t, 'execution') && t.execution != null ? t.execution : null;
        if (execRaw) {
          if (typeof execRaw === 'object' && !Array.isArray(execRaw)
            && hasOwn(execRaw, 'completed') && hasOwn(execRaw, 'required')
            && isCount(execRaw.completed) && isCount(execRaw.required) && execRaw.required > 0
            && execRaw.completed <= execRaw.required) {
            execution = { completed: execRaw.completed, required: execRaw.required };
          } else { execution = { completed: null, required: null }; } /* declared but invalid: unknown, never zero */
        }
        const workersR = rowsOf(t, 'workers', idRow(40), (w) => w, SHOW.ids);
        const reviewsR = rowsOf(t, 'reviews', recordRow, (r) => r.state, SHOW.records);
        const gatesR = rowsOf(t, 'gates', recordRow, (g) => g.state, SHOW.records);
        const dependenciesR = rowsOf(t, 'dependencies', idRow(120), (d) => d, SHOW.dependencies);
        tasks.push({
          id, title: ownStr(t, 'title', 120) || id,
          state, accepted: hasOwn(t, 'accepted') && t.accepted === true,
          execution,
          workers: workersR.shown, workerTotal: workersR.total, workerDropped: workersR.dropped,
          reviews: reviewsR.shown, reviewStates: reviewsR.states, reviewTotal: reviewsR.total, reviewDropped: reviewsR.dropped,
          gates: gatesR.shown, gateStates: gatesR.states, gateTotal: gatesR.total, gateDropped: gatesR.dropped,
          dependencies: dependenciesR.shown, dependencyTotal: dependenciesR.total, dependencyDropped: dependenciesR.dropped,
        });
      }
      capabilities.push({ id: capId, title, dependencies, tasks });
    }
    if (broken) return { availability: raw.availability === 'PARTIAL' ? 'PARTIAL' : 'UNAVAILABLE', reason: (raw.availability === 'PARTIAL' && typeof raw.reason === 'string' && raw.reason.trim() ? clampText(raw.reason, 200) + '; ' : '') + broken + ' declared mission row(s) could not be read, so the population is partial rather than complete', classification: meta.classification };
    let eta = null;
    if (raw.eta != null) {
      const e = raw.eta;
      if (e && typeof e === 'object' && !Array.isArray(e) && e.kind === 'conditional'
        && isFiniteNum(e.low_seconds) && isFiniteNum(e.high_seconds) && e.low_seconds >= 0
        && e.low_seconds <= e.high_seconds && typeof e.basis === 'string' && e.basis.trim()) {
        eta = { kind: 'conditional', low_seconds: e.low_seconds, high_seconds: e.high_seconds, basis: clampText(e.basis, 200) };
      } else if (Object.keys(e || {}).length) {
        eta = { kind: 'invalid', reason: 'conditional ETA fields are incomplete or not conditional' };
      }
    }
    return {
      availability: raw.availability === 'PARTIAL' ? 'PARTIAL' : 'AVAILABLE',
      reason: raw.availability === 'PARTIAL' && typeof raw.reason === 'string' && raw.reason.trim() ? clampText(raw.reason, 200) : null,
      mission: { schema: 'rp-mission-1', scope, populationId, complete, declared, observedAt: clampText(raw.observed_at, 40), capabilities, eta, taskTotal, classification: meta.classification, freshness: meta.freshness, ageSeconds: meta.ageSeconds, provenance: meta.provenance },
    };
  }

  /* A single project's measured acceptance: only a complete, matching, dateable population
     counts. A PARTIAL or synthetic envelope never yields a percentage; a STALE population
     stays measurable but is explicitly historical — a fresher continuation record can never
     relabel a stale mission observation as current work. */
  function projectMission(project) {
    const v = project && project.mission ? project.mission : null;
    if (!v || v.availability !== 'AVAILABLE') return { known: false, reason: v ? (v.reason || ('mission reading is ' + v.availability)) : 'no mission contract supplied by this source' };
    const m = v.mission;
    if (m.freshness === 'UNKNOWN') return { known: false, reason: 'the mission observation moment is undateable (missing, invalid or in the future), so no current acceptance is drawn' };
    if (!m.complete) return { known: false, reason: 'declared population is not complete, so no fraction of it is a measured acceptance' };
    if (m.declared == null || m.taskTotal !== m.declared) {
      return { known: false, reason: 'declared task count (' + (m.declared == null ? 'missing' : m.declared) + ') does not match the population read (' + m.taskTotal + ')' };
    }
    const tasks = m.capabilities.flatMap((c) => c.tasks);
    const accepted = tasks.filter((t) => t.accepted && ACCEPTING_STATES.includes(t.state)).length;
    return {
      known: true, accepted, declared: tasks.length, percent: percentOf(accepted, tasks.length),
      scope: m.scope || 'declared mission scope', populationId: m.populationId,
      freshness: m.freshness, observedAt: m.observedAt, historical: m.freshness === 'STALE',
      eta: m.eta && m.eta.kind === 'conditional' ? m.eta : null,
      counts: stateCounts(tasks), capabilities: m.capabilities.map((c) => ({
        id: c.id, title: c.title, dependencies: c.dependencies,
        accepted: c.tasks.filter((t) => t.accepted && ACCEPTING_STATES.includes(t.state)).length,
        declared: c.tasks.length, tasks: c.tasks,
      })),
    };
  }

  /* Global mission acceptance: every declared comparable population, complete, no overlap,
     no double count — or no percentage at all. A workstream subset is never release completion.
     `meta.populationPartial` marks a snapshot whose project population was TRUNCATED or had
     malformed rows dropped before this point: charting the surviving subset would present a
     partial universe as the whole one, so the global aggregate is refused outright. */
  function missionAcceptance(projects, meta) {
    if (meta && (meta.populationPartial || (meta.dropped | 0) > 0)) {
      return { known: false, reason: (meta.dropped || 'one or more') + ' project row(s) in this snapshot were malformed or truncated and could not be read, so the project population is partial and no global task acceptance is drawn over the remaining subset' };
    }
    if (!Array.isArray(projects) || projects.length === 0) {
      return { known: false, reason: 'no registered project readings are present' };
    }
    const per = projects.map(projectMission);
    const refusing = per.filter((r) => !r.known);
    if (refusing.length) {
      return { known: false, reason: refusing.length + ' of ' + projects.length + ' project population(s) refuse a measured acceptance, so no global task acceptance is drawn' };
    }
    const undateable = per.filter((r) => r.freshness === 'UNKNOWN');
    if (undateable.length) {
      return { known: false, reason: undateable.length + ' population observation moment(s) are undateable, so no global acceptance is drawn' };
    }
    const populations = new Set(per.map((r) => r.populationId));
    if (populations.size > 1) {
      return { known: false, reason: 'projects declare ' + populations.size + ' different population namespaces, which are not comparable into one population' };
    }
    let accepted = 0, declared = 0;
    const keys = new Set();
    for (const p of projects) {
      for (const c of p.mission.mission.capabilities) for (const t of c.tasks) {
        const key = p.id + '·' + t.id;
        if (keys.has(key)) return { known: false, reason: 'a task key repeats across projects, so the global population would double count it' };
        keys.add(key);
        if (t.accepted && ACCEPTING_STATES.includes(t.state)) accepted++;
      }
      declared = addExact(declared, p.mission.mission.taskTotal);
      if (declared == null) return { known: false, reason: 'the summed population leaves the exact integer range' };
    }
    const historical = per.some((r) => r.historical);
    return {
      known: true, accepted, declared, percent: percentOf(accepted, declared), populationId: [...populations][0], projects: projects.length,
      historical, freshness: historical ? 'STALE' : 'FRESH',
      note: historical ? 'at least one included population is STALE by its own observation moment; this aggregate is explicitly historical, not current worker activity' : null,
    };
  }

  function stateCounts(tasks) {
    const out = {};
    for (const s of TASK_STATES) out[s] = 0;
    for (const t of tasks) out[t.state] = (out[t.state] || 0) + 1;
    return out;
  }

  /* coordination: explicit role assignments only — never inferred from worker labels. The
     backend envelope (availability/freshness/classification/provenance) is honored first. */
  function validateCoordination(raw, nowMs) {
    if (raw == null) return { availability: 'UNAVAILABLE', reason: 'no coordination contract supplied; explicit role assignments are unobserved' };
    if (typeof raw !== 'object' || Array.isArray(raw)) return { availability: 'UNAVAILABLE', reason: 'coordination contract is not an object' };
    const gate = envelopeGate(raw, 'coordination');
    if (gate) return { availability: gate.availability, reason: gate.reason };
    const meta = envelopeMeta(raw, nowMs);
    if (meta.classification === 'DEMO') {
      return { availability: 'SYNTHETIC', reason: 'the source itself classifies this coordination evidence DEMO/synthetic; declared synthetic data is never shown as current REAL routing', classification: 'DEMO', freshness: meta.freshness };
    }
    if (raw.schema !== 'rp-coordination-1') return { availability: 'UNAVAILABLE', reason: 'coordination schema is not rp-coordination-1', classification: meta.classification, freshness: meta.freshness };
    if (typeof raw.observed_at !== 'string' || !raw.observed_at) return { availability: 'UNAVAILABLE', reason: 'coordination observation moment missing', classification: meta.classification };
    if (!parseMoment(raw.observed_at)) return { availability: 'UNAVAILABLE', reason: 'coordination observed_at is not a valid timestamp, so assignments cannot be dated', classification: meta.classification };
    if (!Array.isArray(raw.assignments)) return { availability: 'UNAVAILABLE', reason: 'coordination declares no assignments', classification: meta.classification };
    const assignments = [];
    const seen = new Set();
    let broken = 0;
    for (const a of raw.assignments.slice(0, LIMITS.assignments)) {
      if (!a || typeof a !== 'object' || Array.isArray(a)) { broken++; continue; }
      const id = typeof a.id === 'string' && a.id.trim() ? clampText(a.id, 60) : null;
      const role = typeof a.role === 'string' && ROLES.includes(a.role) ? a.role : null;
      if (!id || !role) { broken++; continue; }
      if (seen.has(id)) { broken++; continue; }
      seen.add(id);
      assignments.push({
        id, role,
        provider: typeof a.provider === 'string' && a.provider.trim() ? clampText(a.provider, 80) : null,
        model: typeof a.model === 'string' && a.model.trim() ? clampText(a.model, 80) : null,
        model_version: typeof a.model_version === 'string' && a.model_version.trim() ? clampText(a.model_version, 40) : null,
        client: typeof a.client === 'string' && a.client.trim() ? clampText(a.client, 80) : null,
        route: typeof a.route === 'string' && a.route.trim() ? clampText(a.route, 80) : null,
        state: typeof a.state === 'string' ? clampText(a.state, 20) : 'unknown',
        task: typeof a.task === 'string' && a.task.trim() ? clampText(a.task, 120) : null,
      });
    }
    const handoffs = Array.isArray(raw.handoffs) ? raw.handoffs.filter((h) => h && typeof h === 'object').slice(0, LIMITS.handoffs).map((h) => ({
      at: clampText(String(h.time == null ? h.at : (h.time || h.at)), 40),
      from: clampText(String(h.from == null ? '' : h.from), 60),
      to: clampText(String(h.to == null ? '' : h.to), 60),
      event: clampText(String(h.event == null ? '' : h.event), 160),
    })) : [];
    return {
      availability: broken || raw.availability === 'PARTIAL' ? 'PARTIAL' : 'AVAILABLE',
      reason: broken ? broken + ' coordination assignment(s) could not be read, so the role population is partial'
        : (raw.availability === 'PARTIAL' && typeof raw.reason === 'string' && raw.reason.trim() ? clampText(raw.reason, 200) : null),
      coordination: {
        observedAt: clampText(raw.observed_at, 40),
        freshness: meta.freshness,
        ageSeconds: meta.ageSeconds,
        classification: meta.classification,
        provenance: meta.provenance,
        mode: typeof raw.mode === 'string' && raw.mode.trim() ? clampText(raw.mode, 120) : null,
        assignments, handoffs,
      },
    };
  }

  /* Role distribution: only explicit assignments count; `work` counts and declared worker
     rows are surfaced separately and never re-labelled as roles. ACTIVE means the assignment
     itself declares an observed active/running state — completed, paused, standby, queued and
     unknown assignments are declared history or unobserved, never current activity. A
     coordination reading whose own observation moment is undateable keeps its rows but no
     active count; a STALE reading is explicitly historical. */
  function roleReadings(project) {
    const v = project && project.coordination ? project.coordination : null;
    const workers = project ? project.workers : null;
    const roles = v && (v.availability === 'AVAILABLE' || v.availability === 'PARTIAL') && v.coordination ? v.coordination : null;
    const freshness = roles ? roles.freshness : null;
    const dateable = freshness === 'FRESH' || freshness === 'STALE';
    const activeStates = dateable && freshness === 'FRESH';
    const byRole = roles ? ROLES.map((r) => {
      const assignments = roles.assignments.filter((a) => a.role === r);
      const active = activeStates ? assignments.filter((a) => ACTIVE_ASSIGNMENT_STATES.includes(a.state)).length : null;
      return { role: r, assignments, active, total: assignments.length };
    }) : null;
    const activeTotal = byRole ? (activeStates ? byRole.reduce((s, r) => s + (r.active || 0), 0) : null) : null;
    return {
      rolesAvailable: !!roles && v.availability === 'AVAILABLE',
      rolesPartial: !!roles && v.availability === 'PARTIAL',
      rolesReason: v ? (v.reason || (v.availability === 'SYNTHETIC' ? v.reason : 'no coordination contract supplied; explicit role assignments are unobserved')) : 'no coordination contract supplied; explicit role assignments are unobserved',
      rolesSynthetic: !!v && v.availability === 'SYNTHETIC',
      byRole,
      mode: roles ? roles.mode : null,
      freshness,
      observedAt: roles ? roles.observedAt : null,
      historical: freshness === 'STALE',
      activeTotal,
      activeKnown: activeStates,
      workers: {
        availability: workers ? workers.availability : 'UNAVAILABLE',
        rows: workers ? workers.rows : [],
        counts: workers ? workers.counts : null,
      },
    };
  }

  /* git: an explicit observed contract only; a missing remote is unavailable, never zero.
     The backend envelope is honored: REFUSED/UNAVAILABLE refuse, PARTIAL keeps the observed
     local side but never invents a remote, a DEMO classification never enters REAL charts,
     and an observation moment that cannot be dated (invalid or in the future) marks the
     reading's freshness UNKNOWN — its rows may show, its window does not ground "today". */
  function validateGit(raw, nowMs) {
    if (raw == null) return { availability: 'UNAVAILABLE', reason: 'no Git observation contract supplied by this source' };
    if (typeof raw !== 'object' || Array.isArray(raw)) return { availability: 'UNAVAILABLE', reason: 'Git contract is not an object' };
    const gate = envelopeGate(raw, 'git');
    if (gate) return { availability: gate.availability, reason: gate.reason };
    const meta = envelopeMeta(raw, nowMs);
    if (meta.classification === 'DEMO') {
      return { availability: 'SYNTHETIC', reason: 'the source itself classifies this Git evidence DEMO/synthetic; declared synthetic data is never charted as current REAL repository activity', classification: 'DEMO', freshness: meta.freshness };
    }
    if (typeof raw.availability === 'string' && raw.availability !== 'AVAILABLE' && raw.availability !== 'PARTIAL') {
      return { availability: 'UNAVAILABLE', reason: typeof raw.reason === 'string' && raw.reason.trim() ? clampText(raw.reason, 200) : 'the source declares no Git observation' };
    }
    const observedMoment = parseMoment(raw.observed_at);
    if (typeof raw.observed_at === 'string' && raw.observed_at && !observedMoment) {
      return { availability: 'UNAVAILABLE', reason: 'git observed_at is not a valid timestamp, so the observation window cannot be established' };
    }
    const daily = (side) => {
      if (!side || typeof side !== 'object' || !Array.isArray(side.daily)) return null;
      const out = {};
      for (const d of side.daily.slice(0, LIMITS.gitDays)) {
        if (!d || typeof d !== 'object') continue;
        if (typeof d.date !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(d.date)) continue;
        if (!isCount(d.count) || d.count > LIMITS.gitCommitsPerDay) continue;
        out[d.date] = out[d.date] == null ? d.count : addExact(out[d.date], d.count);
        if (out[d.date] == null) return null; /* an unexactable day total is not a reading */
      }
      return out;
    };
    const local = raw.local && typeof raw.local === 'object' ? {
      daily: daily(raw.local),
      total: isCount(raw.local.total) ? raw.local.total : null,
      last: typeof raw.local.last_commit === 'string' ? clampText(raw.local.last_commit, 80) : null,
      branch: typeof raw.local.branch === 'string' ? clampText(raw.local.branch, 80) : null,
      head: typeof raw.local.head === 'string' ? clampText(raw.local.head, 80) : null,
    } : { daily: null, total: null, last: null, branch: null, head: null };
    const remoteRaw = raw.remote === null ? null : raw.remote;
    const remote = remoteRaw && typeof remoteRaw === 'object' ? {
      daily: daily(remoteRaw),
      total: isCount(remoteRaw.total) ? remoteRaw.total : null,
      last: typeof remoteRaw.last_commit === 'string' ? clampText(remoteRaw.last_commit, 80) : null,
      branch: typeof remoteRaw.branch === 'string' ? clampText(remoteRaw.branch, 80) : null,
      head: typeof remoteRaw.head === 'string' ? clampText(remoteRaw.head, 80) : null,
    } : null;
    const comparable = raw.comparable === true;
    const ahead = comparable && remote ? (isCount(raw.ahead) ? raw.ahead : null) : null;
    const behind = comparable && remote ? (isCount(raw.behind) ? raw.behind : null) : null;
    return {
      availability: raw.availability === 'PARTIAL' ? 'PARTIAL' : 'AVAILABLE',
      partial: raw.availability === 'PARTIAL',
      reason: raw.availability === 'PARTIAL' && typeof raw.reason === 'string' && raw.reason.trim() ? clampText(raw.reason, 200) : null,
      git: {
        observedAt: typeof raw.observed_at === 'string' ? clampText(raw.observed_at, 40) : null,
        freshness: meta.freshness,
        classification: meta.classification,
        provenance: meta.provenance,
        scope: typeof raw.scope === 'string' && raw.scope.trim() ? clampText(raw.scope, 200) : null,
        local, remote, comparable,
        /* no remote / not comparable → null, never zero */
        ahead: remote && comparable ? ahead : null,
        behind: remote && comparable ? behind : null,
        remoteReason: remote ? null : 'no safe comparable remote ref was observed; absence is not a zero count',
      },
    };
  }

  /* --- resource windows: fresh native quota windows, each row its own reading --------- */
  function quotaWindows(project) {
    const rows = project && Array.isArray(project.resources) ? project.resources : [];
    return rows.slice(0, LIMITS.resourceRows).map((r) => {
      const nativeRemaining = isFiniteNum(r.native_remaining) ? r.native_remaining : null;
      const nativeLimit = isFiniteNum(r.native_limit) ? r.native_limit : null;
      let percent = isFiniteNum(r.remaining_percentage) && r.remaining_percentage >= 0 && r.remaining_percentage <= 100 ? r.remaining_percentage : null;
      if (percent == null && nativeRemaining != null && nativeLimit != null && nativeLimit > 0 && nativeRemaining <= nativeLimit) {
        percent = Math.round((nativeRemaining / nativeLimit) * 10000) / 100;
      }
      const native = nativeLimit != null || nativeRemaining != null;
      return {
        pool: r.pool_id ? clampText(r.pool_id, 80) : null,
        kind: r.kind ? clampText(r.kind, 40) : null,
        window: r.window ? clampText(r.window, 40) : null,
        name: r.window_name ? clampText(r.window_name, 40) : (r.window ? clampText(r.window, 40) : (r.kind ? clampText(r.kind, 40) : 'unnamed window')),
        native, nativeRemaining, nativeLimit,
        nativeUnit: r.native_unit ? clampText(r.native_unit, 40) : null,
        percent,
        availability: r.availability === 'AVAILABLE' || r.availability === 'UNAVAILABLE' ? r.availability : null,
        freshness: r.freshness ? clampText(r.freshness, 20) : 'UNKNOWN',
        observedAt: r.observed_at ? clampText(r.observed_at, 40) : null,
        resetsAt: r.resets_at ? clampText(r.resets_at, 40) : null,
        planning: r.planning ? clampText(r.planning, 80) : null,
      };
    });
  }

  /* --- the snapshot -------------------------------------------------------------------- */
  function sanitizeWork(w) {
    const out = {};
    for (const k of WORK_KEYS) out[k] = isCount(w && w[k]) ? w[k] : null;
    return out;
  }
  function sanitizeWorkers(w) {
    if (!w || typeof w !== 'object') return { availability: 'UNAVAILABLE', rows: [], counts: null };
    const availability = ['AVAILABLE', 'PARTIAL', 'UNAVAILABLE'].includes(w.availability) ? w.availability : 'UNAVAILABLE';
    const rows = Array.isArray(w.rows) ? w.rows.filter((r) => r && typeof r === 'object').slice(0, LIMITS.workers).map((r) => ({
      id: typeof r.id === 'string' && r.id.trim() ? clampText(r.id, 80) : null,
      label: typeof r.label === 'string' && r.label.trim() ? clampText(r.label, 120) : null,
      state: typeof r.state === 'string' && WORKER_STATES.includes(r.state) ? r.state : 'unknown',
      startedAt: typeof r.started_at === 'string' ? clampText(r.started_at, 40) : null,
      updatedAt: typeof r.updated_at === 'string' ? clampText(r.updated_at, 40) : null,
      finishedAt: typeof r.finished_at === 'string' ? clampText(r.finished_at, 40) : null,
      freshness: typeof r.freshness === 'string' && FRESHNESS.includes(r.freshness) ? r.freshness : 'UNKNOWN',
      ageSeconds: isCount(r.age_seconds) ? r.age_seconds : null,
      elapsedSeconds: isCount(r.elapsed_seconds) ? r.elapsed_seconds : null,
      modelRequested: typeof r.model_requested === 'string' ? clampText(r.model_requested, 80) : null,
      modelObserved: typeof r.model_observed === 'string' ? clampText(r.model_observed, 80) : null,
      providerRequested: typeof r.provider_requested === 'string' ? clampText(r.provider_requested, 80) : null,
      providerObserved: typeof r.provider_observed === 'string' ? clampText(r.provider_observed, 80) : null,
    })).filter((r) => r.id) : [];
    let counts = null;
    if (w.counts && typeof w.counts === 'object' && !Array.isArray(w.counts)) {
      counts = {};
      for (const s of WORKER_STATES) counts[s] = isCount(w.counts[s]) ? w.counts[s] : null;
    }
    return { availability, rows, counts };
  }
  function sanitizeVerification(raw) {
    const own = (o, k) => !!o && typeof o === 'object' && Object.prototype.hasOwnProperty.call(o, k);
    const rows = [];
    if (Array.isArray(raw)) for (let i = 0; i < Math.min(raw.length, LIMITS.rows); i++) if (own(raw, String(i))) rows.push(raw[i]);
    return rows.map((v) => {
      if (!v || typeof v !== 'object' || Array.isArray(v)) return null;
      const name = own(v, 'name') && typeof v.name === 'string' ? clampText(v.name, 80) : '';
      const sourceValue = own(v, 'value') && typeof v.value === 'string' ? v.value : '';
      const value = clampText(sourceValue, LIMITS.text);
      const rawKind = own(v, 'kind') && typeof v.kind === 'string' ? v.kind : '';
      const kind = ['text', 'record', 'list', 'other'].includes(rawKind) ? rawKind : 'other';
      const candidateSchema = own(v, 'schema') && typeof v.schema === 'string' ? v.schema : null;
      const schema = ['rp-mission-1', 'rp-coordination-1'].includes(candidateSchema) ? candidateSchema : null;
      const s = own(v, 'summary') && v.summary && typeof v.summary === 'object' && !Array.isArray(v.summary) ? v.summary : null;
      const summary = {};
      const str = (key, limit) => { if (own(s, key) && typeof s[key] === 'string') summary[key] = clampText(s[key], limit); };
      if (s && kind === 'text') str('status', LIMITS.text);
      if (s && schema === 'rp-mission-1') {
        str('scope', 120); str('observed_at', 40); str('population_id', 120);
        if (own(s, 'complete') && typeof s.complete === 'boolean') summary.complete = s.complete;
        if (own(s, 'declared_tasks') && isCount(s.declared_tasks)) summary.declared_tasks = s.declared_tasks;
        if (own(s, 'capabilities') && isCount(s.capabilities)) summary.capabilities = s.capabilities;
      } else if (s && schema === 'rp-coordination-1') {
        str('mode', 80); str('observed_at', 40);
        if (own(s, 'assignments') && isCount(s.assignments)) summary.assignments = s.assignments;
      } else if (s && schema == null && kind === 'record') {
        if (own(s, 'fields') && Array.isArray(s.fields)) summary.fields = s.fields.filter((x) => typeof x === 'string').slice(0, 24).map((x) => clampText(x, 80));
        if (own(s, 'scalars') && s.scalars && typeof s.scalars === 'object' && !Array.isArray(s.scalars)) {
          const scalars = {};
          for (const key of Object.keys(s.scalars).slice(0, 6)) {
            const x = s.scalars[key];
            if (typeof x === 'string') scalars[clampText(key, 80)] = clampText(x, 120);
            else if (typeof x === 'boolean' || (typeof x === 'number' && Number.isFinite(x))) scalars[clampText(key, 80)] = x;
          }
          summary.scalars = scalars;
        }
      } else if (s && kind === 'list' && own(s, 'items') && isCount(s.items)) summary.items = s.items;
      return {
        name, value, kind, schema, summary,
        valueTruncated: sourceValue.split(/\s+/).join(' ').length > LIMITS.text,
        kindDeclared: ['text', 'record', 'list', 'other'].includes(rawKind),
        detail: own(v, 'detail') && typeof v.detail === 'string' ? v.detail.slice(0, 4000) : '',
        detailTruncated: own(v, 'detail_truncated') && typeof v.detail_truncated === 'boolean' ? v.detail_truncated : false,
      };
    }).filter(Boolean);
  }
  function sanitizeProject(p, position, nowMs) {
    if (!p || typeof p !== 'object' || Array.isArray(p)) return { err: 'entry ' + position + ' is not an object' };
    const id = typeof p.id === 'string' && p.id.trim() ? clampText(p.id, 80) : null;
    if (!id) return { err: 'entry ' + position + ' declares no id' };
    const arr = (v, what) => Array.isArray(v) ? v.filter((x) => x && typeof x === 'object' && !Array.isArray(x)).slice(0, LIMITS.rows) : [];
    let progress = null;
    if (p.progress && typeof p.progress === 'object') {
      const completed = p.progress.completed, required = p.progress.required;
      const label = typeof p.progress.label === 'string' && p.progress.label.trim() ? clampText(p.progress.label, 120) : null;
      if (isCount(completed) && isCount(required) && required > 0 && completed <= required && label) {
        progress = { completed, required, label, percent: percentOf(completed, required) };
      }
    }
    let eta = null;
    if (p.eta && typeof p.eta === 'object' && typeof p.eta.at === 'string' && p.eta.at.trim()
      && typeof p.eta.basis === 'string' && p.eta.basis.trim()) {
      eta = { at: clampText(p.eta.at, 40), basis: clampText(p.eta.basis, 200) };
    }
    return {
      ok: true, id,
      name: clampText(p.name || id, 120),
      tier: typeof p.tier === 'string' ? clampText(p.tier, 20) : 'unknown',
      state: typeof p.state === 'string' && p.state.trim() ? clampText(p.state, 40) : 'UNKNOWN',
      stateReason: typeof p.state_reason === 'string' ? clampText(p.state_reason, LIMITS.text) : null,
      capability: typeof p.capability === 'string' && p.capability.trim() ? clampText(p.capability, 120) : null,
      nextAction: typeof p.next_action === 'string' && p.next_action.trim() ? clampText(p.next_action, LIMITS.text) : null,
      sourceUpdatedAt: typeof p.source_updated_at === 'string' ? clampText(p.source_updated_at, 40) : null,
      freshness: typeof p.freshness === 'string' && FRESHNESS.includes(p.freshness) ? p.freshness : 'UNKNOWN',
      ageSeconds: isCount(p.age_seconds) ? p.age_seconds : null,
      progress, eta,
      elapsedSeconds: isCount(p.elapsed_seconds) ? p.elapsed_seconds : null,
      work: sanitizeWork(p.work),
      workers: sanitizeWorkers(p.workers),
      blockers: arr(p.blockers).map((b) => ({
        kind: clampText(String(b.kind == null ? '' : b.kind), 20),
        detail: clampText(String(b.detail == null ? '' : b.detail), LIMITS.text),
        blocks: Array.isArray(b.blocks) ? b.blocks.filter((x) => typeof x === 'string').map((x) => clampText(x, 120)).slice(0, LIMITS.blockers) : [],
      })),
      tasks: arr(p.tasks).map((t) => ({
        id: clampText(String(t.id == null ? '' : t.id), 80),
        title: clampText(String(t.title == null ? '' : t.title), 120),
        status: clampText(String(t.status == null ? '' : t.status), 40),
        dependency: typeof t.dependency === 'string' ? clampText(t.dependency, 80) : null,
      })).filter((t) => t.id && t.title),
      events: arr(p.events).map((e) => ({
        at: clampText(String(e.at == null ? '' : e.at), 40),
        kind: clampText(String(e.kind == null ? '' : e.kind), 40),
        text: clampText(String(e.text == null ? '' : e.text), LIMITS.eventText),
      })).filter((e) => e.at),
      verification: sanitizeVerification(Object.prototype.hasOwnProperty.call(p, 'verification') ? p.verification : null),
      resources: arr(p.resources).slice(0, LIMITS.resourceRows),
      warnings: Array.isArray(p.warnings) ? p.warnings.filter((w) => typeof w === 'string').map((w) => clampText(w, LIMITS.text)).slice(0, 16) : [],
      mission: validateMission(p.mission, nowMs),
      coordination: validateCoordination(p.coordination, nowMs),
      git: validateGit(p.git, nowMs),
    };
  }
  function validateSnapshot(raw, nowMs) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return { ok: false, reason: 'body is not an object' };
    if (raw.schema !== SCHEMA) return { ok: false, reason: 'unexpected schema ' + clampText(JSON.stringify(String(raw.schema).slice(0, 40)), 60) };
    if (typeof raw.observed_at !== 'string' || !raw.observed_at) return { ok: false, reason: 'missing observed_at' };
    if (typeof raw.revision !== 'string' || !raw.revision || raw.revision.length > 512) return { ok: false, reason: 'missing/oversized revision' };
    if (!Array.isArray(raw.projects)) return { ok: false, reason: 'projects is not an array' };
    if (raw.projects.length > LIMITS.projects) return { ok: false, reason: 'too many project entries (' + raw.projects.length + ')' };
    const projects = [];
    const warnings = [];
    const ids = new Set();
    let dropped = 0; /* malformed/truncated rows: the surviving population is PARTIAL, never the whole universe */
    for (const w of (Array.isArray(raw.warnings) ? raw.warnings : []).slice(0, 32)) {
      if (typeof w === 'string') warnings.push({ source: 'registry', text: clampText(w, LIMITS.text) });
    }
    for (let i = 0; i < raw.projects.length; i++) {
      const r = sanitizeProject(raw.projects[i], i + 1, nowMs);
      if (r.err) { dropped++; warnings.push({ source: 'snapshot', text: 'ignored malformed project entry: ' + r.err + ' — the remaining project population is PARTIAL, not the whole universe' }); continue; }
      if (ids.has(r.id)) { dropped++; warnings.push({ source: 'snapshot', text: 'duplicate project id ' + JSON.stringify(r.id) + '; ids must identify exactly one row each — the project population is PARTIAL, not the whole universe' }); continue; }
      ids.add(r.id);
      for (const w of r.warnings) warnings.push({ source: r.name, text: w });
      projects.push(r);
    }
    return { ok: true, snapshot: { schema: SCHEMA, observedAt: clampText(raw.observed_at, 40), revision: clampText(raw.revision, 512), projects, warnings, droppedProjects: dropped, populationComplete: dropped === 0 } };
  }

  /* --- distinct readings the pages must keep distinct ---------------------------------- */
  function etaReadings(project) {
    const pm = projectMission(project);
    const conditional = pm.known && pm.eta ? { range: fmtSecondsRange(pm.eta.low_seconds, pm.eta.high_seconds), basis: pm.eta.basis } : null;
    return {
      conditional, /* mission contract's conditional range — gates must clear first */
      wallClock: project.eta ? { at: project.eta.at, basis: project.eta.basis } : null, /* source-forecast moment */
      releaseCompletion: null, /* never claimed: mission acceptance is not release completion */
    };
  }

  /* Source failures → Data Health. Critical refusals stay visible banners; the rest group
     inside one expandable disclosure. Transport state is NOT a source failure. */
  const CRITICAL_MARKERS = ['could not be read', 'cannot be read', 'could not be observed', 'not read', 'refused', 'degraded', 'unreadable'];
  function dataHealth(snapshot) {
    const critical = [];
    const grouped = [];
    if (!snapshot) return { critical, grouped };
    for (const w of snapshot.warnings || []) {
      const text = w.text || '';
      const isCritical = CRITICAL_MARKERS.some((m) => text.toLowerCase().includes(m));
      (isCritical ? critical : grouped).push({ source: w.source || 'snapshot', text });
    }
    for (const p of snapshot.projects || []) {
      if (p.state === 'UNKNOWN' && p.stateReason) {
        critical.push({ source: p.name, text: 'source refusal: ' + p.stateReason + ' — the reading is UNKNOWN, not idle' });
      }
      for (const w of p.warnings || []) {
        if (p.state === 'UNKNOWN') continue; /* already critical */
        const isCritical = CRITICAL_MARKERS.some((m) => w.toLowerCase().includes(m));
        (isCritical ? critical : grouped).push({ source: p.name, text: w });
      }
    }
    return { critical: critical.slice(0, 32), grouped: grouped.slice(0, 64) };
  }

  /* --- preferences: allowlisted presentation values only -------------------------------
   * Every key keeps its previously persisted values AND its previous default, so an
   * existing stored preference still validates exactly as before; each dimension only
   * gains one further allowlisted choice (tone +soft, type +small, density +spacious,
   * spacing +tight, graphs +balanced, tz +System). rail stays expanded/collapsed only.
   * Motion keeps exactly two meaningful choices: system follows the OS reduced-motion
   * setting and reduce always disables motion — a separate 'off' would be inert (it
   * disables motion identically to reduce), so it is not allowlisted; a stored legacy
   * 'off' value is dropped by validatePrefs and safely defaults to 'system'.
   * Mode, authority and any unknown key are never preferences. */
  const PREF_KEYS = {
    tone: ['black', 'graphite', 'soft'],
    type: ['small', 'standard', 'large'],
    density: ['compact', 'comfortable', 'spacious'],
    spacing: ['tight', 'standard', 'relaxed'],
    graphs: ['compact', 'balanced', 'full'],
    motion: ['system', 'reduce'],
    tz: TIMEZONES,
    rail: ['expanded', 'collapsed'],
  };
  const PREF_DEFAULTS = { tone: 'black', type: 'standard', density: 'comfortable', spacing: 'standard', graphs: 'full', motion: 'system', tz: 'System', rail: 'expanded' };
  function validatePrefs(stored) {
    const out = {};
    for (const key of Object.keys(PREF_DEFAULTS)) out[key] = PREF_DEFAULTS[key];
    if (stored && typeof stored === 'object' && !Array.isArray(stored)) {
      for (const key of Object.keys(PREF_KEYS)) {
        /* OWN property only: a value merely inherited from a stored object's prototype
           chain (or from Object.prototype) is untrusted presentation input and is dropped. */
        if (!Object.prototype.hasOwnProperty.call(stored, key)) continue;
        const v = stored[key];
        if (typeof v === 'string' && PREF_KEYS[key].includes(v)) out[key] = v;
      }
    }
    return out; /* unknown keys, wrong types and non-allowlisted values are dropped, not trusted */
  }

  /* Host zone, read only through Intl and always through a safe fallback: an Intl
     failure or an unusable value resolves to UTC, never to a crash or to a guess. */
  function systemTimeZone() {
    try {
      const z = Intl.DateTimeFormat().resolvedOptions().timeZone;
      return typeof z === 'string' && z ? z : 'UTC';
    } catch (e) { return 'UTC'; }
  }
  /* A preference tz resolves to the concrete zone a formatter will use: 'System' follows
     the OS at call time; a named zone must be one of the frozen allowlisted zones;
     anything else falls back to UTC (never trusted as an arbitrary zone string). */
  function resolveZone(tz) {
    if (tz === 'System') return systemTimeZone();
    return TIMEZONES.includes(tz) ? tz : 'UTC';
  }
  function zoneLabel(tz, zone) {
    if (tz === 'System') return zone;         /* the resolved host zone is its own label */
    return zone === 'UTC' ? 'UTC' : 'Rome';   /* the two frozen named zones keep their labels */
  }

  /* Display-timezone rendering: the source moment is unchanged; only its presentation
     moves. Falls back to the raw text when the zone cannot be used. */
  function formatInZone(isoText, tz) {
    const zone = resolveZone(tz);
    const text = String(isoText == null ? '' : isoText);
    const moment = new Date(text);
    if (isNaN(moment.getTime())) return text || '—';
    try {
      const fmt = new Intl.DateTimeFormat('en-GB', {
        timeZone: zone, year: 'numeric', month: 'short', day: '2-digit',
        hour: '2-digit', minute: '2-digit', hour12: false,
      });
      return fmt.format(moment) + ' ' + zoneLabel(tz, zone);
    } catch (e) { return text; }
  }
  /* Exact rendering for tooltips / accessibility text: identical instant and zone as
     formatInZone — the compact form below only drops presentation, never precision. */
  function formatTime(isoText, tz) { return formatInZone(isoText, tz); }
  /* Compact timestamp for dense surfaces (worker rows, previews): same instant, same
     resolved zone, day + short month + HH:MM. Undateable input returns the raw text
     bounded, exactly like the exact form — never a fabricated moment. */
  function compactTime(isoText, tz) {
    const zone = resolveZone(tz);
    const text = String(isoText == null ? '' : isoText);
    const moment = new Date(text);
    if (isNaN(moment.getTime())) return clampText(text || '—', 24);
    try {
      /* en-GB renders "22 Oct, 10:00"; the compact form drops the separator for dense
         surfaces: "22 Oct 10:00". Same instant, same resolved zone as the exact form. */
      return new Intl.DateTimeFormat('en-GB', {
        timeZone: zone, day: '2-digit', month: 'short',
        hour: '2-digit', minute: '2-digit', hour12: false,
      }).format(moment).replace(', ', ' ');
    } catch (e) { return clampText(text, 24); }
  }

  global.MCDomain = {
    SCHEMA, MAX_EXACT_COUNT, LIMITS, TASK_STATES, ACCEPTING_STATES, WORKER_STATES, ROLES,
    WORK_KEYS, FRESHNESS, ROUTE_VOCABULARY, TIMEZONES, PREF_KEYS, PREF_DEFAULTS,
    ENVELOPE_AVAILABILITY, ACTIVE_ASSIGNMENT_STATES,
    esc, clampText, isCount, isIntIn, isFiniteNum, addExact, percentOf, fmtInt, fmtSecondsRange,
    parseMoment, validateMission, projectMission, missionAcceptance, stateCounts,
    validateCoordination, roleReadings, validateGit, quotaWindows,
    validateSnapshot, etaReadings, dataHealth, validatePrefs, formatInZone,
    systemTimeZone, resolveZone, formatTime, compactTime,
  };
})(typeof window !== 'undefined' ? window : globalThis);
