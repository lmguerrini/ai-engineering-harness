'use strict';
/* Mission Control — the DEMO / SYNTHETIC DATA fixture. ENTIRE FILE IS SYNTHETIC.
 *
 * This module is a frozen, public-safe, self-contained demonstration world. It never performs
 * or arranges any fetch, EventSource, WebSocket, provider request, record write, approval or
 * dispatch, and it is never substituted into REAL mode: the app controller consults it only
 * when the operator explicitly selects DEMO. `snapshot()` shapes the same world through the
 * same rp-live-dashboard-1 (+ optional mission/coordination/git extension) contract the live
 * server emits, so DEMO exercises the identical validation/derivation path as REAL.
 *
 * Coherence contract (checked by tools/tests/mission_control_ui_oracles.cjs):
 * 3 projects · 36 declared tasks · 18 accepted · 8 operational agents · 2 pending decisions,
 * agreeing on every page. The optional strategic coordinator is an uninstantiated
 * architectural illustration and is never counted as an active agent.
 *
 * No archived observed-data.js content is copied here: REAL mode reads only the live server.
 */
(function (global) {
  const CLOCK = '2026-10-21T14:32:00+00:00';
  const POPULATION = 'demo-demo-2026-equalcount';

  /* --- declared world ------------------------------------------------------ */
  const cap = (id, title, names, states, etaMin, deps) => ({
    id, title, eta: etaMin, deps: deps || [],
    tasks: names.map((name, i) => ({
      id: id + '.' + (i + 1), name,
      state: states[i],
      steps: states[i] === 'verified' || states[i] === 'review' ? [8, 8]
        : states[i] === 'running' ? [0, 8] : [0, 8],
      accepted: states[i] === 'verified',
    })),
  });
  const V = (n) => Array(n).fill('verified');

  const projects = [
    { id: 'consumer-b', name: 'Consumer-B', mission: 'Checkout flow reliability', phase: 'Capability execution',
      current: 'B3', currentTask: 'B3.1', capabilities: [
        cap('B1', 'Checkout foundation', ['Input schema', 'Cart adapter', 'Price rounding', 'Baseline checks'], V(4), [0, 0]),
        cap('B2', 'Payment orchestration', ['Session envelope', 'Retry policy', 'Replay fixtures', 'Regression pass'], V(4), [0, 0], ['B1']),
        cap('B3', 'Status experience', ['Status bridge', 'Keyboard paths', 'Interface scope', 'Integration checks'],
          ['running', 'review', 'blocked', 'queued'], [32, 47], ['B2'])] },
    { id: 'consumer-a', name: 'Consumer-A', mission: 'Scheduled report export jobs', phase: 'Parallel implementation',
      current: 'A2', currentTask: 'A3.1', capabilities: [
        cap('A1', 'Export foundation', ['Export schema', 'Format contract', 'Fixture loader', 'Baseline checks'], V(4), [0, 0]),
        cap('A2', 'Rendering contract', ['Request framing', 'Validation cases', 'API edge cases', 'Performance probe'],
          ['verified', 'verified', 'running', 'running'], [18, 25], ['A1']),
        cap('A3', 'Delivery verification', ['Contract sign-off', 'End-to-end fixtures', 'Output review', 'Acceptance checks'],
          ['blocked', 'queued', 'queued', 'queued'], [28, 40], ['A2'])] },
    { id: 'consumer-e', name: 'Consumer-E', mission: 'Notification delivery service', phase: 'Implementation + review',
      current: 'E2', currentTask: 'E2.1', capabilities: [
        cap('E1', 'Channel foundation', ['Topic schema', 'Opt-in handshake', 'Identity envelope', 'Baseline checks'], V(4), [0, 0]),
        cap('E2', 'Dispatch coordination', ['Queue sync', 'Template cache', 'Accessible controls', 'Load fixtures'],
          ['running', 'running', 'review', 'queued'], [18, 30], ['E1']),
        cap('E3', 'Session acceptance', ['Replay checks', 'Resilience cases', 'Fresh review', 'Acceptance report'],
          ['queued', 'queued', 'queued', 'queued'], [45, 60], ['E2'])] },
  ];

  /* Per-task synthetic detail: execution steps, elapsed, conditional ETA, latest event. */
  const detail = {
    'B3.1': { steps: [6, 10], elapsed: 11, eta: [8, 12], latest: 'Timeout checks rerun' },
    'B3.2': { steps: [8, 8], elapsed: 9, eta: [4, 7], latest: 'Independent keyboard review started' },
    'A2.3': { steps: [3, 6], elapsed: 14, eta: [12, 18], latest: 'Boundary cases under test' },
    'A2.4': { steps: [1, 4], elapsed: 15, eta: [10, 16], latest: 'Benchmark fixture prepared' },
    'E2.1': { steps: [2, 5], elapsed: 9, eta: [11, 17], latest: 'Queue ordering checks running' },
    'E2.2': { steps: [3, 4], elapsed: 6, eta: [4, 8], latest: 'Template cache probes passed' },
    'E2.3': { steps: [8, 8], elapsed: 9, eta: [3, 6], latest: 'Accessibility review checkpoint recorded' },
  };
  const tasksOf = (p) => p.capabilities.flatMap((c) => c.tasks);
  const byId = (id) => projects.flatMap(tasksOf).find((t) => t.id === id) || null;
  for (const p of projects) for (const c of p.capabilities) for (const t of c.tasks) {
    const d = detail[t.id];
    if (d) { t.steps = d.steps; t.elapsed = d.elapsed; t.eta = d.eta; t.latest = d.latest; }
    t.deps = c.deps;
  }

  /* 8 operational agents: 1 operational coordinator + 5 implementation workers + 2 reviewers. */
  const agents = [
    { id: 'C0', provider: 'codex', role: 'operational_coordinator', project: null, task: null },
    { id: 'W01', provider: 'glm', role: 'implementation_worker', project: 'consumer-b', task: 'B3.1' },
    { id: 'W02', provider: 'glm', role: 'implementation_worker', project: 'consumer-a', task: 'A2.3' },
    { id: 'W03', provider: 'vendor_d', role: 'implementation_worker', project: 'consumer-a', task: 'A2.4' },
    { id: 'W04', provider: 'glm', role: 'implementation_worker', project: 'consumer-e', task: 'E2.1' },
    { id: 'W05', provider: 'qwen', role: 'implementation_worker', project: 'consumer-e', task: 'E2.2' },
    { id: 'R01', provider: 'vendor_g', role: 'independent_reviewer', project: 'consumer-b', task: 'B3.2' },
    { id: 'R02', provider: 'vendor_g', role: 'independent_reviewer', project: 'consumer-e', task: 'E2.3' },
  ];
  for (const a of agents) if (a.task) byId(a.task).worker = a.id;

  /* The eight-route vocabulary (route/client/vendor/model are distinct fields; aliases are
     explicitly synthetic; no route is qualified by this fixture). */
  const providers = [
    { id: 'codex', name: 'Codex', vendor: 'OpenAI', client: 'Codex CLI', route: 'demo/coordinator', model: 'demo/codex-coordinator', role: 'Coordinator', slots: 1, active: 1, effort: 'High · illustrative', input: 18400, output: 6200, success: 3, blocked: 0, failed: 0, inflight: 1, duration: 24, latency: 1.1, history: [1, 1, 1, 1, 1, 1], windows: [{ name: 'Planning allowance', remaining: 62, total: 100, unit: 'demo units', reset: '15:10 · demo clock', native: false }] },
    { id: 'claude', name: 'Claude Code', vendor: 'Anthropic / client', client: 'Claude Code', route: 'Excluded', model: null, role: 'No inference', slots: 0, active: 0, effort: null, input: 0, output: 0, success: 0, blocked: 0, failed: 0, inflight: 0, duration: null, latency: null, history: [0, 0, 0, 0, 0, 0], windows: [] },
    { id: 'glm', name: 'GLM / Z.ai', vendor: 'Z.ai', client: 'Illustrative direct worker', route: 'demo/implementation', model: 'demo/glm-worker', role: 'Implementation', slots: 4, active: 3, effort: 'Standard · illustrative', input: 182000, output: 42000, success: 13, blocked: 1, failed: 1, inflight: 3, duration: 186, latency: 1.8, history: [1, 2, 2, 3, 3, 3], windows: [{ name: 'Five-hour', remaining: 20440, total: 28000, unit: 'credits', reset: '17:10 · demo clock', native: true }, { name: 'Weekly', remaining: 89600, total: 140000, unit: 'credits', reset: 'Tue 17:30 · demo calendar', native: true }] },
    { id: 'vendor_d', name: 'Vendor D', vendor: 'Vendor D', client: 'Illustrative public-safe worker', route: 'demo/public-safe', model: 'demo/vendor_d-worker', role: 'Public-safe implementation', slots: 2, active: 1, effort: 'Standard · illustrative', input: 46000, output: 12000, success: 4, blocked: 1, failed: 0, inflight: 1, duration: 142, latency: 2.2, history: [0, 0, 1, 1, 1, 1], windows: [{ name: 'Request allowance', remaining: 78, total: 100, unit: 'demo requests', reset: 'No reset modeled', native: false }] },
    { id: 'vendor_g', name: 'Vendor G', vendor: 'Vendor G', client: 'Illustrative review client', route: 'demo/public-review', model: 'demo/vendor_g-reviewer', role: 'Public-safe reviews', slots: 2, active: 2, effort: 'Review · illustrative', input: 26000, output: 8000, success: 6, blocked: 0, failed: 0, inflight: 2, duration: 82, latency: 1.6, history: [0, 1, 1, 1, 2, 2], windows: [{ name: 'Review allowance', remaining: 50, total: 80, unit: 'demo requests', reset: 'No reset modeled', native: false }] },
    { id: 'vendor_x', name: 'Vendor X', vendor: 'Vendor X', client: 'Illustrative analysis client', route: 'demo/standby-analysis', model: 'demo/vendor_x-analyst', role: 'Standby', slots: 1, active: 0, effort: null, input: 8000, output: 1800, success: 2, blocked: 0, failed: 0, inflight: 0, duration: 64, latency: 2.4, history: [1, 1, 0, 0, 0, 0], windows: [{ name: 'Analysis allowance', remaining: 12, total: 20, unit: 'demo requests', reset: 'No reset modeled', native: false }] },
    { id: 'kimi', name: 'Kimi', vendor: 'Moonshot AI', client: 'Illustrative analysis client', route: 'demo/standby-context', model: 'demo/kimi-analyst', role: 'Standby', slots: 1, active: 0, effort: null, input: 4200, output: 1000, success: 1, blocked: 0, failed: 0, inflight: 0, duration: 57, latency: 2.0, history: [0, 1, 0, 0, 0, 0], windows: [{ name: 'Context allowance', remaining: 40, total: 50, unit: 'demo requests', reset: 'No reset modeled', native: false }] },
    { id: 'qwen', name: 'Qwen local', vendor: 'Local / Qwen family', client: 'Illustrative local runner', route: 'demo/local-sandbox', model: 'demo/qwen-local', role: 'Local implementation', slots: 1, active: 1, effort: 'Medium · illustrative', input: 38000, output: 9000, success: 4, blocked: 0, failed: 0, inflight: 1, duration: 215, latency: 3.1, history: [0, 0, 0, 1, 1, 1], windows: [], memory: [14, 24] },
  ];
  const providerById = (id) => providers.find((p) => p.id === id) || providers[2];

  const decisions = [
    { id: 'D01', project: 'consumer-b', task: 'B3.3', title: 'Confirm interface scope', owner: 'Founder', impact: 'Blocks the interface-scope task', options: ['Keep the current interface boundary', 'Request a revised boundary'], state: 'Pending', age: '12m · scenario', next: 'Scope confirmation before integration checks' },
    { id: 'D02', project: 'consumer-a', task: 'A3.1', title: 'Confirm contract sign-off', owner: 'Founder', impact: 'Gates the delivery-verification capability', options: ['Accept the reviewed fixture contract', 'Return the contract for review'], state: 'Pending', age: '7m · scenario', next: 'A2 checks must finish before A3 can proceed' },
  ];

  const quality = [
    { project: 'consumer-b', suite: 'Unit checks', passed: 92, failed: 0 },
    { project: 'consumer-b', suite: 'Browser checks', passed: 28, failed: 4 },
    { project: 'consumer-a', suite: 'Unit checks', passed: 76, failed: 0 },
    { project: 'consumer-a', suite: 'Contract checks', passed: 18, failed: 2 },
    { project: 'consumer-e', suite: 'Unit checks', passed: 64, failed: 0 },
    { project: 'consumer-e', suite: 'Accessibility', passed: 20, failed: 0 },
  ];

  const events = [
    { time: '14:32', project: 'consumer-e', type: 'review', title: 'Accessibility review checkpoint', detail: 'R02 · E2.3 · independent review' },
    { time: '14:31', project: 'consumer-b', type: 'check', title: 'Timeout checks rerun', detail: 'W01 · B3.1 · 6/10 execution steps' },
    { time: '14:29', project: 'consumer-a', type: 'check', title: 'Boundary cases under test', detail: 'W02 · A2.3 · current task' },
    { time: '14:27', project: 'consumer-e', type: 'worker', title: 'Dispatch probes passed', detail: 'W05 · E2.2 · local demo route' },
    { time: '14:25', project: 'consumer-a', type: 'decision', title: 'Contract sign-off requested', detail: 'D02 · founder decision pending' },
    { time: '14:23', project: 'consumer-b', type: 'review', title: 'Keyboard review started', detail: 'R01 · B3.2 · acceptance pending' },
    { time: '14:20', project: 'consumer-b', type: 'decision', title: 'Interface scope decision requested', detail: 'D01 · founder decision pending' },
    { time: '14:17', project: 'consumer-a', type: 'worker', title: 'Performance probe dispatched', detail: 'W03 · A2.4 · public-safe fixture' },
    { time: '14:12', project: 'consumer-e', type: 'worker', title: 'Dispatch coordination started', detail: 'E2 · parallel work within declared scope' },
    { time: '14:12', project: 'consumer-b', type: 'check', title: 'Payment orchestration accepted', detail: 'B2 · four tasks independently accepted' },
  ];
  const historyTimes = ['13:42', '13:52', '14:02', '14:12', '14:22', '14:32'];
  const throughput = [3, 5, 4, 4, 1, 1];
  const acceptedAt = { B1: ['13:42', '13:42', '13:52', '13:52'], B2: ['14:02', '14:02', '14:12', '14:12'], A1: ['13:52', '13:52', '14:02', '14:12'], A2: ['14:22', '14:32'], E1: ['13:42', '13:52', '14:02', '14:12'] };
  for (const p of projects) for (const c of p.capabilities) c.tasks.forEach((t, i) => {
    if (t.accepted && acceptedAt[c.id]) t.acceptedAt = acceptedAt[c.id][i] || null;
  });

  /* Public-safe synthetic Git fixture: fictional repositories, one identity namespace per
     repository, fixed rolling UTC range, explicit reachable commit-object sets. The divergent
     example (3 local-only / 1 remote-only despite a total difference of 2) keeps total-count
     subtraction from ever posing as unpublished-work logic. */
  const git = {
    start: '2025-10-22', end: '2026-10-21', year: 2026,
    refresh: '21 Oct 2026 · 14:32 UTC · synthetic',
    definition: 'Unique commit objects by committed-at UTC day, reachable from the selected branch tip; merges included. Same fictional repositories and identity namespace on both sides.',
    repos: projects.map((p, i) => {
      const common = Array.from({ length: 56 + i * 12 }, (_, n) => ({
        id: p.id + '-fixture-' + n,
        date: new Date(Date.UTC(2025, 9, 22 + ((n * 13 + i * 7) % 360))).toISOString().slice(0, 10),
      }));
      const localOnly = Array.from({ length: i + 2 }, (_, n) => ({ id: p.id + '-local-' + n, date: '2026-10-' + (20 + n % 2) }));
      const remoteOnly = i === 1 ? [{ id: p.id + '-remote-0', date: '2026-10-21' }] : [];
      return {
        project: p.id, repo: p.name + ' / demo repository', branch: 'demo/main',
        namespace: 'shared-fictional-' + p.id, comparable: true,
        local: [...common, ...localOnly], remote: [...common, ...remoteOnly],
        localHead: 'demo-' + p.id + '-L', remoteHead: 'demo-' + p.id + '-R',
        lastLocal: '21 Oct · 14:28 UTC · synthetic', lastRemote: '21 Oct · 14:10 UTC · synthetic',
      };
    }),
  };

  /* Optional future strategic coordination: an uninstantiated architectural illustration,
     never a ninth active agent. */
  const coordinationMeta = {
    mode: 'Delegated economy · architectural illustration', implemented: false,
    meta: { model: 'Claude Opus · illustrative', provider: 'Anthropic · illustrative', client: 'Not instantiated', state: 'Optional strategic role · not dispatched' },
    handoffs: [
      { project: 'consumer-a', time: '14:17', from: 'Codex', to: 'W03 / Vendor D', event: 'Performance probe brief assigned · synthetic' },
      { project: 'consumer-e', time: '14:12', from: 'Codex', to: 'W04 / GLM', event: 'Dispatch task brief assigned · synthetic' },
      { project: 'consumer-b', time: '14:23', from: 'Codex', to: 'R01 / Vendor G', event: 'Independent review brief assigned · synthetic' },
    ],
  };

  /* --- shaping helpers ----------------------------------------------------- */
  const counts = (items) => Object.fromEntries(
    ['verified', 'running', 'review', 'blocked', 'queued'].map((s) => [s, items.filter((t) => t.state === s).length]));
  const acceptedCount = (items) => items.filter((t) => t.accepted && (t.state === 'verified' || t.state === 'completed')).length;
  const daily = (commits) => {
    const out = {};
    for (const c of commits) out[c.date] = (out[c.date] || 0) + 1;
    return Object.keys(out).map((date) => ({ date, count: out[date] })).sort((a, b) => a.date < b.date ? -1 : 1);
  };
  const resourceRows = (p) => {
    const demoDate = CLOCK.slice(0, 10);
    const weekdayIndex = { Sun: 0, Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6 };
    const resetMoment = (reset) => {
      if (reset === 'No reset modeled') return null;
      const clock = reset.match(/^(\d{2}:\d{2}) · demo clock$/);
      if (clock) return demoDate + 'T' + clock[1] + ':00Z';
      const calendar = reset.match(/^(Sun|Mon|Tue|Wed|Thu|Fri|Sat) (\d{2}:\d{2}) · demo calendar$/);
      if (!calendar) return null;
      const date = new Date(demoDate + 'T00:00:00Z');
      const delta = (weekdayIndex[calendar[1]] - date.getUTCDay() + 7) % 7 || 7;
      date.setUTCDate(date.getUTCDate() + delta);
      return date.toISOString().slice(0, 10) + 'T' + calendar[2] + ':00Z';
    };
    const used = agents.filter((a) => a.project === p.id).map((a) => providerById(a.provider));
    const seen = new Set(); const rows = [];
    for (const v of used) {
      if (seen.has(v.id)) continue; seen.add(v.id);
      for (const w of v.windows) rows.push({
        pool_id: 'demo/' + v.id, kind: null, window: null,
        remaining: Math.round(w.remaining / w.total * 10000) / 100, unit: w.unit,
        freshness: 'FRESH', observed_at: CLOCK, resets_at: resetMoment(w.reset),
        window_name: w.name, native_remaining: w.native ? w.remaining : null,
        native_limit: w.native ? w.total : null, native_unit: w.native ? w.unit : null,
        remaining_percentage: Math.round(w.remaining / w.total * 10000) / 100,
        availability: 'AVAILABLE', planning: w.native ? null : w.remaining + ' / ' + w.total + ' ' + w.unit,
      });
    }
    return rows;
  };
  const missionExtension = (p) => {
    const k = counts(tasksOf(p));
    return {
      schema: 'rp-mission-1', scope: p.mission, population_id: POPULATION, complete: true,
      declared_tasks: 12, observed_at: CLOCK,
      capabilities: p.capabilities.map((c) => ({
        id: c.id, title: c.title, dependencies: c.deps.slice(),
        tasks: c.tasks.map((t) => ({
          id: p.id + '/' + t.id, title: t.name, state: t.state, accepted: t.accepted,
          execution: { completed: t.steps[0], required: t.steps[1] },
          workers: t.worker ? [t.worker] : [],
          reviews: t.state === 'review' ? [{ id: 'R0' + (t.worker === 'R01' ? 1 : 2), state: 'active' }] : [],
          gates: t.state === 'blocked' ? [{ id: decisions.find((d) => d.task === t.id)?.id || 'GATE', state: 'pending' }] : [],
          dependencies: [],
        })),
      })),
      eta: { kind: 'conditional', low_seconds: p.capabilities[2].eta[0] * 60, high_seconds: p.capabilities[2].eta[1] * 60, basis: 'Synthetic conditional range after required gates clear; human wait time unbounded' },
      demo_state_counts: k,
    };
  };
  const coordinationExtension = (p) => ({
    schema: 'rp-coordination-1', observed_at: CLOCK,
    mode: coordinationMeta.mode,
    assignments: agents.filter((a) => a.project === p.id || a.project === null).map((a) => {
      const v = providerById(a.provider);
      return {
        id: a.id, role: a.role, provider: v.name, model: v.model || null,
        model_version: null, client: v.client, route: v.route,
        state: a.project === null ? 'standby' : 'active', task: a.task ? p.id + '/' + a.task : null,
      };
    }),
    handoffs: coordinationMeta.handoffs.filter((h) => h.project === p.id),
    implemented: coordinationMeta.implemented,
    optional_strategy: coordinationMeta.meta,
  });
  const gitExtension = (p) => {
    const r = git.repos.find((x) => x.project === p.id);
    return {
      availability: 'AVAILABLE', observed_at: CLOCK, freshness: 'FRESH',
      scope: r.repo + ' · ' + r.branch + ' · rolling 365d committed-at UTC',
      local: { daily: daily(r.local), total: r.local.length, last_commit: r.lastLocal, branch: r.branch, head: r.localHead },
      remote: { daily: daily(r.remote), total: r.remote.length, last_commit: r.lastRemote, branch: r.branch, head: r.remoteHead },
      comparable: r.comparable, namespace: r.namespace,
      ahead: r.local.filter((c) => !r.remote.some((x) => x.id === c.id)).length,
      behind: r.remote.filter((c) => !r.local.some((x) => x.id === c.id)).length,
    };
  };

  const snapshot = () => ({
    schema: 'rp-live-dashboard-1', observed_at: CLOCK, revision: 'demo-synthetic-fixed-0001',
    warnings: [],
    projects: projects.map((p) => {
      const k = counts(tasksOf(p));
      const blocked = k.blocked > 0;
      /* A blocked task never pauses the whole project: while any task is running, in review
         or queued the scenario state stays IN_PROGRESS. Only a project whose every
         non-accepted task waits on the declared founder gate reads BLOCKED_ON_HUMAN. */
      const executing = k.running + k.review + k.queued;
      const halted = blocked && executing === 0;
      return {
        id: p.id, name: p.name, tier: 'active',
        state: halted ? 'BLOCKED_ON_HUMAN' : (executing > 0 ? 'IN_PROGRESS' : 'ACTIONABLE_WORK_READY'),
        state_reason: halted ? 'every non-accepted task waits on a declared founder gate'
          : blocked ? 'executing; one task waits on a declared founder gate'
            : 'declared work is ready and executing',
        capability: p.capabilities.find((c) => c.id === p.current).title,
        next_action: blocked ? 'resolve the pending founder gate' : 'continue the current capability',
        source_updated_at: CLOCK, freshness: 'FRESH', age_seconds: 0,
        progress: { completed: acceptedCount(tasksOf(p)), required: 12, label: 'declared mission tasks (equal-count synthetic scope)' },
        eta: null, elapsed_seconds: 3600,
        work: { active: k.running, queued: k.queued, blocked: k.blocked, completed: k.verified },
        workers: {
          availability: 'AVAILABLE',
          rows: agents.filter((a) => a.project === p.id).map((a) => ({
            id: a.id, label: byId(a.task)?.name || null, state: byId(a.task)?.state === 'review' ? 'running' : 'running',
            started_at: CLOCK, updated_at: CLOCK, finished_at: null, freshness: 'FRESH', age_seconds: 0,
            elapsed_seconds: byId(a.task)?.elapsed * 60 || null,
            model_requested: providerById(a.provider).model, model_observed: null,
            provider_requested: providerById(a.provider).name, provider_observed: null,
          })),
          counts: null, /* intentionally not asserted: roles are never inferred from worker rows */
        },
        blockers: blocked ? decisions.filter((d) => d.project === p.id).map((d) => ({ kind: 'human', detail: d.title + ' — ' + d.impact, blocks: [d.task] })) : [],
        tasks: p.capabilities.find((c) => c.id === p.current).tasks.map((t) => ({ id: t.id, title: t.name, status: t.state, dependency: null })),
        events: events.filter((e) => e.project === p.id).map((e) => ({ at: '2026-10-21T' + e.time + ':00+00:00', kind: e.type === 'decision' ? 'wait declared' : e.type === 'review' ? 'reading written' : e.type, text: e.title + ' · ' + e.detail })),
        verification: quality.filter((q) => q.project === p.id).map((q) => ({ name: 'suite · ' + q.suite, value: q.passed + ' passed / ' + q.failed + ' failed cases (synthetic)' })),
        resources: resourceRows(p),
        warnings: [],
        mission: missionExtension(p), coordination: coordinationExtension(p), git: gitExtension(p),
      };
    }),
  });

  const DEMO = Object.freeze({
    kind: 'DEMO / SYNTHETIC DATA', clock: '14:32', date: '21 OCT · SCENARIO TIME', population: POPULATION,
    observedAt: CLOCK, projects, providers, agents, decisions, quality, events,
    historyTimes, throughput, git, coordination: coordinationMeta,
    counts: Object.freeze(counts(projects.flatMap(tasksOf))),
    accepted: acceptedCount(projects.flatMap(tasksOf)),
    projectCounts: Object.freeze(projects.map((p) => acceptedCount(tasksOf(p)))),
  });

  function freezeDeep(v) {
    if (v && typeof v === 'object' && !Object.isFrozen(v)) { Object.freeze(v); for (const x of Object.values(v)) freezeDeep(x); }
    return v;
  }
  freezeDeep(DEMO);

  global.MCFixture = {
    DEMO,
    POPULATION,
    snapshot: () => snapshot(),   /* a fresh unfrozen copy per call; DEMO itself stays frozen */
    projectTasks: tasksOf,
    providerById,
  };
})(typeof window !== 'undefined' ? window : globalThis);
