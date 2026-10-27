'use strict';
/* Mission Control — page logic.
 *
 * Every page renders from ONE validated view model: the sanitized rp-live-dashboard-1
 * snapshot (mission / coordination / git extensions included when the source supplies them).
 * The SAME renderers serve DEMO (the frozen fixture shaped through the identical contract)
 * and REAL (the live server), so the two modes can never drift into different claims.
 * DEMO-only enrichments (quality suites, throughput history, provider illustration,
 * strategic coordination illustration) are read from MCFixture.DEMO and are always wrapped
 * in visible DEMO / SYNTHETIC labels; REAL renders them as explicit unavailability rather
 * than inventing them.
 *
 * Read-only by construction: navigation and inspection only. No page emits an approve,
 * dispatch, cancel, pause or release control, and no metric is ever derived beyond its
 * declared denominator.
 */
(function (global) {
  const D = global.MCDomain;
  const C = global.MCComponents;
  const esc = C.esc;

  const PAGE_NAMES = {
    overview: 'Mission Control', projects: 'Projects', project: 'Project Workspace',
    execution: 'Mission Execution', quality: 'Quality Checks', activity: 'Activity',
    capacity: 'Capacity', decisions: 'Decisions & HITL', git: 'Git & GitHub',
    projectgit: 'Project Git & GitHub', coordination: 'Coordination & Routing', settings: 'Settings',
  };
  const NAV = [['overview', 'Overview'], ['projects', 'Projects'], ['execution', 'Mission Execution'],
    ['quality', 'Quality Checks'], ['activity', 'Activity'], ['capacity', 'Capacity'],
    ['decisions', 'Decisions'], ['git', 'Git & GitHub'], ['settings', 'Settings']];

  /* --- shared view-model helpers -------------------------------------------------- */
  function byId(ctx, id) {
    const list = ctx.snapshot ? ctx.snapshot.projects : [];
    return list.find((p) => p.id === id) || list[0] || null;
  }
  function allEvents(ctx) {
    const out = [];
    for (const p of (ctx.snapshot ? ctx.snapshot.projects : [])) {
      for (const e of p.events) out.push({ at: e.at, kind: e.kind, text: e.text, project: p.name });
    }
    return out.sort((a, b) => (a.at < b.at ? 1 : a.at > b.at ? -1 : 0)).slice(0, 40);
  }
  function workSummary(ctx) {
    const s = { active: 0, queued: 0, blocked: 0, completed: 0, unknown: 0 };
    const reporting = new Set();
    for (const p of (ctx.snapshot ? ctx.snapshot.projects : [])) {
      let anyUnknown = false;
      let reportsWork = true;
      for (const k of D.WORK_KEYS) {
        if (p.work[k] == null) { anyUnknown = true; reportsWork = false; continue; }
        const sum = D.addExact(s[k], p.work[k]);
        if (sum == null) { anyUnknown = true; reportsWork = false; continue; }
        s[k] = sum;
      }
      if (reportsWork) reporting.add(p.id);
      if (anyUnknown) s.unknown++;
    }
    s.reporting = reporting;
    return s;
  }
  function conciseBlockerTitle(text) {
    const value = String(text || 'Declared blocker');
    const sentence = value.match(/^.*?[.!?](?:\s|$)/);
    if (sentence) return sentence[0].trim();
    const clause = value.match(/^.*?(?:;|:| — | – )(?:\s|$)/);
    return clause ? clause[0].trim().replace(/[;:,—–-]+$/, '') : value;
  }
  function blockerKindLabel(kind) {
    const value = String(kind || 'blocker');
    return value.toLowerCase() === 'human' ? 'Human decision' : value.replace(/[_-]+/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
  }
  function nextDeclaredAction(ctx) {
    const projects = ctx.snapshot ? ctx.snapshot.projects : [];
    const p = projects.find((x) => x.nextAction && !x.blockers.length && x.state !== 'BLOCKED_ON_HUMAN');
    return p ? p.nextAction : null;
  }
  function workerSummary(ctx) {
    const s = { availability: { AVAILABLE: 0, PARTIAL: 0, UNAVAILABLE: 0 }, running: 0, rows: 0, runningKnown: true };
    for (const p of (ctx.snapshot ? ctx.snapshot.projects : [])) {
      const w = p.workers;
      if (w.availability in s.availability) s.availability[w.availability]++;
      s.rows += w.rows.length;
      if (w.counts && D.isCount(w.counts.running)) s.running = D.addExact(s.running, w.counts.running) ?? s.running;
      else s.runningKnown = false;
    }
    if (ctx.snapshot && !ctx.snapshot.populationComplete) s.runningKnown = false;
    return s;
  }
  function stateGroups(ctx) {
    /* Null-prototype accumulator: project states are clamped source strings and may be
       spelled like inherited Object properties (constructor, __proto__, toString…), which
       a plain {} would silently merge, lose or coerce into non-numeric junk. Every project
       is counted exactly once as its own key here. */
    const g = Object.create(null);
    for (const p of (ctx.snapshot ? ctx.snapshot.projects : [])) g[p.state] = (g[p.state] || 0) + 1;
    return g;
  }
  const demo = () => global.MCFixture ? global.MCFixture.DEMO : null;
  const isDemo = (ctx) => ctx.mode === 'demo';
  const demoLabel = (ctx) => isDemo(ctx) ? ' ' + C.modeTag('demo') : '';

  /* Compact dense-surface timestamp: the SAME source moment, presented compactly in the
     selected display timezone. The exact ORIGINAL source string (seconds/offset intact,
     not minute-rounded) is preserved in the machine-readable datetime attribute and in a
     hover/AT title together with the exact long form; an undateable declared value (e.g.
     the demo fixture's bare "14:32" clock) is shown as its bounded raw text — never
     fabricated into a moment. Sorting/order is the caller's own and never touched. */
  function compactEventTime(at, tz) {
    const dateable = D.parseMoment(at);
    return '<time' + (dateable ? ' datetime="' + esc(at) + '" title="' + esc(at) + ' · ' + esc(D.formatTime(at, tz)) + '"'
      : ' title="declared value is not a parseable moment — shown verbatim, never fabricated"')
      + '>' + esc(D.compactTime(at, tz)) + '</time>';
  }

  function verificationCard(project, v, tz) {
    const title = v.name.replace(/[_-]+/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()) || 'Evidence';
    const kind = ['text', 'list', 'record', 'other'].includes(v.kind) ? v.kind : null;
    const type = !v.kindDeclared ? 'type not declared' : v.schema === 'rp-mission-1' ? 'continuation evidence · mission record'
      : v.schema === 'rp-coordination-1' ? 'coordination record'
        : kind === 'text' ? 'text' : kind === 'list' ? 'list'
          : kind === 'record' ? 'structured record' : kind === 'other' ? 'other' : 'type not declared';
    const s = v.summary && typeof v.summary === 'object' ? v.summary : {};
    const value = typeof v.value === 'string' ? v.value : '';
    const detail = typeof v.detail === 'string' ? v.detail : '';
    const source = detail.trim() ? detail : value;
    const sourceIsDetail = !!detail.trim();
    const sourceTruncated = sourceIsDetail ? !!v.detailTruncated : !!v.valueTruncated;
    let parsedSource, sourceParses = false, sourceIsStructured = false;
    if (source.trim()) {
      try { parsedSource = JSON.parse(source); sourceParses = true; sourceIsStructured = parsedSource !== null && typeof parsedSource === 'object'; } catch (_) { /* ordinary text unless its declared kind requires JSON */ }
    }
    const valueAtSourceLimit = !sourceIsDetail && !v.valueTruncated && !sourceParses && source.length === 200;
    const abbreviated = sourceTruncated || valueAtSourceLimit;
    const malformedJson = !abbreviated && (kind === 'record' || kind === 'list') && source.trim() && !sourceParses;
    const observed = typeof s.observed_at === 'string' && s.observed_at
      ? '<div class="evidence-time">Observed ' + compactEventTime(s.observed_at, tz) + ' <small>freshness not declared</small></div>' : '';
    const pairs = [];
    if (typeof s.scope === 'string') pairs.push(['Scope', s.scope]);
    if (typeof s.population_id === 'string') pairs.push(['Population', s.population_id]);
    if (typeof s.mode === 'string') pairs.push(['Mode', s.mode]);
    if (typeof s.complete === 'boolean') pairs.push(['Complete', s.complete ? 'Declared complete' : 'Not declared complete']);
    if (typeof s.declared_tasks === 'number') pairs.push(['Declared tasks', String(s.declared_tasks)]);
    if (typeof s.capabilities === 'number') pairs.push(['Capabilities', String(s.capabilities)]);
    if (typeof s.assignments === 'number') pairs.push(['Assignments', String(s.assignments)]);
    if (typeof s.items === 'number') pairs.push(['Items', String(s.items)]);
    let summaryMarkup = '';
    if (pairs.length) summaryMarkup += '<dl class="evidence-fields">' + pairs.map(([a, b]) => '<div><dt>' + esc(a) + '</dt><dd>' + esc(b) + '</dd></div>').join('') + '</dl>';
    if (kind === 'record' && (v.schema == null || pairs.length === 0)) {
      const n = Array.isArray(s.fields) ? s.fields.length : Object.keys(s).length;
      summaryMarkup += '<p class="evidence-fallback">structured record · ' + esc(n) + ' fields</p>';
      if (Array.isArray(s.fields) && s.fields.length) summaryMarkup += '<small class="evidence-keys">' + s.fields.map(esc).join(' · ') + '</small>';
    }
    const status = typeof s.status === 'string' ? s.status : '';
    const statusStructured = !!status.trim() && (() => { try { const x = JSON.parse(status); return x !== null && typeof x === 'object'; } catch (_) { return false; } })();
    if (kind === 'text' && status.trim() && !statusStructured) summaryMarkup += '<p class="evidence-status">' + esc(status) + '</p>';
    if (statusStructured) summaryMarkup += '<p class="evidence-fallback">Structured status is available in technical details.</p>';
    const canShowTextValue = !sourceIsStructured && !malformedJson && value.trim() && !status.trim() && (!abbreviated || kind === 'text');
    let valueShownInline = false;
    if (canShowTextValue && (!summaryMarkup || (sourceParses && !sourceIsStructured))) { summaryMarkup += '<p class="evidence-status">' + esc(value) + '</p>'; valueShownInline = true; }
    if (kind === 'list' && typeof s.items === 'number' && !pairs.length) summaryMarkup += '<p class="evidence-fallback">' + esc(s.items) + ' items</p>';
    if (!summaryMarkup) summaryMarkup = '<p class="evidence-fallback">' + (sourceIsStructured ? 'structured record · no summary declared by the source' : !source.trim() ? 'unavailable · summary not declared' : 'not declared') + '</p>';
    if (malformedJson) summaryMarkup += '<p class="evidence-fallback">unavailable · declared structured value is not valid JSON</p>';
    if (abbreviated) {
      const note = sourceIsDetail ? 'Technical detail truncated by the source' : valueAtSourceLimit
        ? 'Value reaches the source\'s 200-character limit and may be abbreviated · full source value is not available here'
        : 'Value abbreviated by the 200-character display limit · ' + (detail.trim() ? 'full value is in technical details' : 'full source value is not available here');
      summaryMarkup += '<p class="evidence-fallback">' + note + '</p>';
    }
    const truncated = v.detailTruncated ? '<p class="evidence-truncated">Technical detail truncated.</p>' : '';
    const timeUnavailable = !observed ? '<div class="evidence-time">Observed time not declared · freshness not declared</div>' : '';
    const statusDetail = statusStructured ? '\nDeclared status: ' + status : '';
    const ordinaryCompleteValue = valueShownInline && !abbreviated;
    const detailsContent = detail.trim() ? detail : !value.trim() ? 'Technical details unavailable · not declared'
      : ordinaryCompleteValue ? 'No separate technical detail declared · the full source value is shown above' : value;
    const detailsMarkup = '<details><summary>View technical details</summary><pre>' + esc(detailsContent + statusDetail) + '</pre>' + truncated + '</details>';
    return '<article class="evidence-card"><header><div><h3>' + esc(title) + '</h3><small class="evidence-key">' + esc(v.name) + ' · ' + esc(project) + '</small></div><span class="evidence-type">' + esc(type) + '</span></header>'
      + summaryMarkup + (observed || timeUnavailable)
      + detailsMarkup + '</article>';
  }

  /* --- project cards (both modes) -------------------------------------------------- */
  function projectCard(ctx, p) {
    const pm = D.projectMission(p);
    const pr = p.progress;
    const w = p.work;
    const blocked = (w.blocked || 0) > 0;
    const eta = D.etaReadings(p);
    return C.route('project', 'panel project-card', ''
      + '<div class="project-title"><div><h3>' + esc(p.name) + '</h3>'
      + '<div class="state">' + C.glyph(blocked ? '!' : '•') + esc(p.state) + ' ' + C.freshnessChip(p.freshness) + '</div></div>'
      + (pm.known ? C.ring(pm.accepted, pm.declared, null, pm.accepted + '/' + pm.declared) : C.ring(null, null)) + '</div>'
      + '<div class="capability" title="' + esc(p.capability || pm.scope || 'capability unobserved') + '">' + esc(p.capability || pm.scope || 'capability unobserved') + '</div>'
      + '<div class="task-line">' + (pm.known && pm.capabilities.length
        ? esc(pm.capabilities.map((c) => c.id + ' ' + c.accepted + '/' + c.declared).join(' · '))
        : 'declared mission hierarchy unavailable') + '</div>'
      + (pm.known ? C.bar(pm.accepted, pm.declared) : C.bar(null, null))
      + '<div class="project-meta"><span>' + (pm.known ? pm.accepted + '/' + pm.declared + ' mission tasks accepted' : 'mission acceptance unmeasured') + '</span>'
      + '<span>work ' + (w.active == null ? '—' : w.active) + ' active · ' + (w.blocked == null ? '—' : w.blocked) + ' blocked · waits, not agents</span></div>'
      + '<div class="project-bottom"><span>' + (p.nextAction && !p.blockers.length && p.state !== 'BLOCKED_ON_HUMAN' ? 'next · ' + esc(D.clampText(p.nextAction, 80)) : 'No authorized next action is declared') + '</span>'
      + '<span>' + (eta.conditional ? eta.conditional.range + ' · conditional' : eta.wallClock ? 'forecast ' + esc(D.formatInZone(eta.wallClock.at, ctx.prefs.tz)) : 'ETA unobserved') + '</span></div>',
      { project: p.id, label: 'Open ' + p.name + ' project workspace' });
  }

  function overviewMission(ctx) {
    const snap = ctx.snapshot;
    const ma = D.missionAcceptance(snap ? snap.projects : [], snap ? { populationPartial: !snap.populationComplete, dropped: snap.droppedProjects } : null);
    const ws = workSummary(ctx);
    const states = Object.entries(stateGroups(ctx));
    const top = states.sort((a, b) => b[1] - a[1])[0];
    /* A PARTIAL project population (malformed/truncated rows dropped before validation)
       must not present the surviving subset's modal state as the GLOBAL state: the
       global reading is UNKNOWN with its coverage stated concisely. Incompleteness takes
       precedence over the no-projects reading — a population whose every row was dropped
       is not a truly empty source, so it stays UNKNOWN even with no survivors; only a
       genuinely empty COMPLETE source reads NO PROJECTS OBSERVED. Complete populations
       keep the exact previous heading. */
    const incomplete = !!snap && !snap.populationComplete;
    const workComplete = !incomplete && ws.reporting.size === ((snap ? snap.projects : []).length);
    const none = !snap || !snap.projects.length;
    const heading = incomplete ? 'UNKNOWN' : none ? 'NO PROJECTS OBSERVED' : (top ? top[0] : 'UNKNOWN');
    return '<section class="panel mission"><div class="mission-main"><div>'
      + '<div class="eyebrow">GLOBAL ENGINEERING STATE' + demoLabel(ctx) + '</div>'
      + '<h2>' + esc(heading) + '</h2>'
      + '<div class="row">' + C.glyph(heading === 'UNKNOWN' || heading === 'NO PROJECTS OBSERVED' ? '□' : '•') + esc(snap ? snap.projects.length : 0) + ' registered project readings · states derived from owning continuations'
      + (incomplete ? ' · population incomplete: ' + (snap.droppedProjects || 0) + ' unreadable row(s) — subset coverage only' : '') + '</div></div>'
      + '<div class="mission-acceptance">' + (ma.known ? C.ring(ma.accepted, ma.declared, 'lg', ma.accepted + '/' + ma.declared) : C.ring(null, null, 'lg'))
      + '<span>' + (ma.known ? 'Mission tasks accepted · ' + ma.accepted + '/' + ma.declared : 'Mission acceptance unmeasured') + '</span>'
      + '<small>' + (ma.known ? esc(ma.populationId) : 'Unavailable') + '</small></div></div>'
      + '<div class="mission-stats">'
      + [[ctx.snapshot ? ctx.snapshot.projects.length : 0, 'projects'], [workComplete ? ws.active : '—', 'running items'], [workComplete ? ws.queued : '—', 'queued'], [workComplete ? ws.blocked : '—', 'blocked'], [ws.unknown || incomplete ? '—' : 'complete', 'work reading']]
        .map(([n, t]) => '<div><b>' + esc(n) + '</b><span>' + esc(t) + '</span></div>').join('')
      + '</div>'
      + (!workComplete ? '<div class="scope-note">' + ws.active + ' running · ' + ws.queued + ' queued · ' + ws.blocked + ' blocked — across ' + ws.reporting.size + ' of ' + ((ctx.snapshot ? ctx.snapshot.projects : []).length) + ' projects that report work; work not reported: ' + ((ctx.snapshot ? ctx.snapshot.projects : []).filter((p) => !ws.reporting.has(p.id)).map((p) => esc(p.name)).join(', ') || 'none among registered projects') + ((incomplete && ctx.snapshot.droppedProjects) ? '; ' + ctx.snapshot.droppedProjects + ' unreadable project row(s)' : '') + '</div>' : '')
      + '</section>';
  }
  function overviewDecision(ctx) {
    if (isDemo(ctx)) {
      const dd = demo().decisions;
      return C.route('decisions', 'panel decision-hero', ''
        + '<div class="row spread"><div class="eyebrow">NEXT FOUNDER DECISION</div>' + C.chip(dd.length + ' pending') + C.modeTag('demo') + '</div>'
        + '<h2>' + esc(dd[0].title) + '</h2>'
        + '<div class="decision-path"><b>' + esc(dd[0].id) + ' · ' + esc(dd[0].project) + '</b><span>Scope decision → blocked task → integration checks</span></div>'
        + '<div class="decision-secondary"><b>Then · ' + esc(dd[1].id) + ' / ' + esc(dd[1].project) + '</b><span>' + esc(dd[1].title) + ' · ' + esc(dd[1].next) + '</span></div>'
        + '<div class="row spread"><small>2 task gates · founder review required · inspect-only</small><span class="button small">Review options ↗</span></div>');
    }
    const blocked = (ctx.snapshot ? ctx.snapshot.projects : []).filter((p) => p.blockers.length || p.state === 'BLOCKED_ON_HUMAN');
    if (!blocked.length) {
      return C.route('decisions', 'panel decision-hero', ''
        + '<div class="row spread"><div class="eyebrow">NEXT FOUNDER DECISION</div>' + C.chip('0 pending observed') + '</div>'
        + '<h2>No human gate is declared in this snapshot</h2>'
        + '<div class="decision-next"><b>Next declared action</b><span>' + esc(nextDeclaredAction(ctx) || 'No authorized next action is declared') + '</span></div>'
        + '<div class="row spread"><small>Inspect decisions ↗</small><span class="button small">Decisions ↗</span></div>');
    }
    const first = blocked[0];
    const b = first.blockers[0];
    /* Structured heading only: declared blocker KIND + owning project — never the long
       prose as a headline and never an invented founder action. The full bounded source
       text (blocker detail, else the declared state reason) stays inspectable verbatim
       in a collapsed native disclosure right below it; the Decisions dialog keeps its
       own full inspection path. */
    const kind = b && b.kind ? b.kind : 'blocker';
    const fullText = b && b.detail ? b.detail : (first.stateReason || 'blocked on human');
    const action = nextDeclaredAction(ctx);
    return C.route('decisions', 'panel decision-hero', ''
      + '<div class="row spread"><div class="eyebrow">HUMAN GATES OBSERVED</div>' + C.chip(blocked.length + ' project(s)') + '</div>'
      + '<h2>' + esc(kind) + ' gate · ' + esc(first.name) + '</h2>'
      + '<details class="hero-detail"><summary>Show the declared gate\'s own text</summary>'
      + '<p class="small secondary">' + esc(fullText) + '</p></details>'
      + '<div class="decision-path"><b>' + esc(first.name) + '</b><span>Declared blocker → owning continuation → founder decision</span></div>'
      + (blocked.length > 1 ? '<div class="decision-secondary"><b>Also · ' + esc(blocked.slice(1).map((p) => p.name).join(', ')) + '</b><span>each gate is inspectable on the Decisions page</span></div>' : '')
      + '<div class="decision-next"><b>Next declared action</b><span>' + esc(action || 'No authorized next action is declared') + '</span></div>'
      + '<div class="row spread"><small>' + blocked.length + ' project gate(s) · inspection only, no approval action exists</small><span class="button small">Decisions ↗</span></div>');
  }
  function overviewMetrics(ctx) {
    const ws = workSummary(ctx);
    const wk = workerSummary(ctx);
    const fresh = (ctx.snapshot ? ctx.snapshot.projects : []).filter((p) => p.freshness === 'FRESH').length;
    const stale = (ctx.snapshot ? ctx.snapshot.projects : []).filter((p) => p.freshness === 'STALE').length;
    const freshUnknown = Math.max(0, (ctx.snapshot ? ctx.snapshot.projects.length : 0) - fresh - stale);
    const workComplete = (!ctx.snapshot || ctx.snapshot.populationComplete) && ws.reporting.size === ((ctx.snapshot ? ctx.snapshot.projects : []).length);
    if (isDemo(ctx)) {
      const d = demo();
      const q = d.quality.reduce((s, x) => ({ passed: s.passed + x.passed, failed: s.failed + x.failed }), { passed: 0, failed: 0 });
      const roles = d.agents.reduce((m, a) => (m[a.role] = (m[a.role] || 0) + 1, m), {});
      return '<div class="grid g3 metrics">'
        + C.route('quality', 'panel', C.ring(q.passed, q.passed + q.failed) + '<div><div class="metric-reading">Checks passed</div><div class="metric-caption">' + q.passed + ' passed · ' + q.failed + ' failed synthetic cases</div></div>')
        + C.route('execution', 'panel', '<div class="worker-mark">' + (roles.implementation_worker || 0) + '<span>workers</span></div><div><div class="metric-reading">Coordination roles</div><div class="metric-caption">' + (roles.implementation_worker || 0) + ' workers · ' + (roles.independent_reviewer || 0) + ' reviewers · ' + (roles.operational_coordinator || 0) + ' coordinator</div></div>')
        + C.route('capacity', 'panel', C.ring(fresh, ctx.snapshot.projects.length || 1, null, fresh + '/' + (ctx.snapshot.projects.length || 1)) + '<div><div class="metric-reading">Fresh project readings</div><div class="metric-caption">' + stale + ' stale · connection is separate</div></div>')
        + '</div>';
    }
    return '<div class="grid g3 metrics">'
      + '<section class="panel">' + (!workComplete ? C.ring(null, null) : C.ring(ws.active, D.addExact(ws.active, ws.queued) ?? 0)) + '<div><div class="metric-reading">Work composition</div><div class="metric-caption">' + (workComplete ? ws.active + ' running · ' + ws.queued + ' queued · ' + ws.blocked + ' blocked' : 'Partial work counts · coverage below') + '</div></div></section>'
      + '<section class="panel">' + C.ring(wk.runningKnown ? wk.running : null, null, null, wk.runningKnown ? String(wk.running) : '—') + '<div><div class="metric-reading">Declared worker rows</div><div class="metric-caption">' + wk.rows + ' rows · ' + wk.availability.UNAVAILABLE + ' unavailable</div></div></section>'
      + '<section class="panel">' + C.ring(ctx.snapshot && !ctx.snapshot.populationComplete ? null : fresh, (ctx.snapshot ? ctx.snapshot.projects.length : 0) || 1, null, ctx.snapshot && !ctx.snapshot.populationComplete ? '—' : fresh + '/' + ((ctx.snapshot ? ctx.snapshot.projects.length : 0) || 1)) + '<div><div class="metric-reading">Fresh source readings</div><div class="metric-caption">' + fresh + ' fresh · ' + stale + ' stale · ' + freshUnknown + ' unknown' + (ctx.snapshot && !ctx.snapshot.populationComplete ? ' · population incomplete' : '') + '</div></div></section>'
      + '</div><details class="about-readings"><summary>About these readings</summary><p>Work counts are partial where a project omits a component; unavailable values are not zero. Worker rows describe declared assignments, not roles or current activity. Freshness belongs to each source reading. Mission acceptance is scoped task acceptance, not release completion. ' + esc(D.missionAcceptance(ctx.snapshot ? ctx.snapshot.projects : [], { populationPartial: !!ctx.snapshot && !ctx.snapshot.populationComplete, dropped: ctx.snapshot ? ctx.snapshot.droppedProjects : 0 }).reason || 'Source coverage is shown with each reading.') + '</p></details>';
  }
  function quotaMini(ctx) {
    if (isDemo(ctx)) {
      const d = demo();
      const rows = ['glm', 'codex', 'vendor_d'].map((id) => {
        const v = d.providers.find((p) => p.id === id);
        const native = v.windows.filter((w) => w.native);
        return '<div class="quota-route"><div class="row spread"><b>' + esc(v.name) + '</b><small>' + (native.length ? 'SYNTHETIC NATIVE' : 'QUOTA UNMODELED') + '</small></div>'
          + (native.map((w) => '<div class="quota-line"><span>' + esc(w.name) + ' remaining</span><b>' + D.percentOf(w.remaining, w.total) + '%</b></div>' + C.bar(w.remaining, w.total)).join('')
            || '<div class="meta">No native quota observation · allocation ≠ quota</div>') + '</div>';
      }).join('');
      return '<div class="quota-summary">' + rows + '</div>';
    }
    const windows = [];
    for (const p of (ctx.snapshot ? ctx.snapshot.projects : [])) {
      for (const w of D.quotaWindows(p)) {
        if (w.native && w.availability !== 'UNAVAILABLE') windows.push({ p: p.name, w });
      }
    }
    if (!windows.length) return '<div class="scope-note">No native quota window is attached in this snapshot. Allocation is never quota; no percentage is invented over an unobserved denominator.</div>';
    return '<div class="quota-summary">' + windows.slice(0, 6).map(({ p, w }) => '<div class="quota-route"><div class="row spread"><b>' + esc(w.pool || 'unnamed pool') + ' · ' + esc(w.name) + '</b><small>' + esc(p) + '</small></div>'
      + '<div class="quota-line"><span>native remaining</span><b>' + (w.percent == null ? '—' : w.percent + '%') + '</b></div>'
      + (w.percent == null ? '<div class="unknown-track"></div>' : C.bar(Math.round(w.percent), 100))
      + '<small class="meta">' + D.fmtInt(w.nativeRemaining) + ' / ' + D.fmtInt(w.nativeLimit) + ' ' + esc(w.nativeUnit || '') + ' · ' + esc(w.freshness) + (w.resetsAt ? ' · resets ' + esc(w.resetsAt) : '') + '</small></div>').join('') + '</div>';
  }
  /* The authoritative end of a git reading's observed window: its own observed_at when it
     parses, else its newest observed daily row. Never a hardcoded calendar. */
  function gitWindowEnds(gits) {
    return gits.map((p) => {
      const g = p.git.git;
      const at = D.parseMoment(g.observedAt);
      if (at) return at.toISOString().slice(0, 10);
      const keys = g.local && g.local.daily ? Object.keys(g.local.daily).sort() : [];
      return keys.length ? keys[keys.length - 1] : null;
    });
  }
  function gitMini(ctx) {
    const gits = (ctx.snapshot ? ctx.snapshot.projects : []).filter((p) => p.git && (p.git.availability === 'AVAILABLE' || p.git.availability === 'PARTIAL') && p.git.git);
    if (!gits.length) {
      return '<div class="scope-note">No Git observation contract is attached in this snapshot. No repository scan, fetch, GitHub request or history mapping is performed; a missing remote is not a zero count.</div>';
    }
    const g0 = gits[0].git.git;
    const ends = gitWindowEnds(gits);
    let ahead = 0, behind = 0, local = 0, remote = null, comparable = 0; /* remote stays null until a remote is observed — never a zero */
    for (const p of gits) {
      const g = p.git.git;
      if (g.local.total != null) local = D.addExact(local, g.local.total) ?? local;
      if (g.remote && g.remote.total != null) remote = D.addExact(remote == null ? 0 : remote, g.remote.total) ?? remote;
      if (g.comparable && g.remote) { comparable++; ahead = D.addExact(ahead, g.ahead) ?? ahead; behind = D.addExact(behind, g.behind) ?? behind; }
    }
    const scopeNote = (ctx.snapshot ? ctx.snapshot.projects.length : 0) > gits.length
      ? '<div class="scope-note">Aggregates cover ' + gits.length + ' of ' + (ctx.snapshot ? ctx.snapshot.projects.length : 0) + ' project(s) — only repositories with an attached Git observation; this is not the full selected scope.</div>'
      : '';
    return '<div class="git-summary-counts"><div><strong>' + D.fmtInt(local) + '</strong><span>Local Git · 365d</span></div><div><strong>' + (remote == null ? '—' : D.fmtInt(remote)) + '</strong><span>' + (comparable ? 'GitHub · same scope' : 'remote not observed') + '</span></div></div>'
      + C.gitStrip('local', g0.local ? g0.local.daily : null, ends[0])
      + (g0.remote ? C.gitStrip('remote', g0.remote.daily, ends[0]) : '<div class="scope-note">No comparable remote ref observed — not zero.</div>')
      + '<div class="sync-line">' + (comparable ? ahead + ' ahead · ' + behind + ' behind' : 'ahead / behind unavailable') + ' <span>' + comparable + ' comparable repo(s) of ' + gits.length + '</span></div>'
      + scopeNote
      + '<div class="chart-note">Committed-at UTC repository activity, never profile contributions.</div>';
  }
  function overviewActivity(ctx) {
    const events = isDemo(ctx) ? demo().events.slice(0, 4).map((e) => ({ at: e.time, kind: e.type, text: e.title + ' · ' + e.detail, project: e.project })) : allEvents(ctx).slice(0, 4);
    if (!events.length) return '<div class="scope-note">No timestamped events are declared by any source record. Absence is not inactivity evidence.</div>';
    return '<div class="mini-events">' + events.map((e) => '<div class="mini-event">' + compactEventTime(e.at, ctx.prefs.tz)
      + '<span><b title="' + esc(e.text) + '">' + esc(D.clampText(e.text, 80)) + '</b><small>' + esc(e.project) + ' · ' + esc(e.kind) + '</small></span>' + C.glyph(e.kind === 'decision' ? '◇' : '•') + '</div>').join('') + '</div>'
      + '<div class="chart-note">' + (isDemo(ctx) ? 'Fixed demo clock 14:32 UTC · synthetic scenario events' : 'Compact display in the selected timezone; hover/AT keeps the exact source moment · only events a durable record can date · newest first') + '</div>';
  }
  function overview(ctx) {
    const health = D.dataHealth(ctx.snapshot);
    return '<div class="page-stack overview-content">'
      + '<div class="grid ratio overview-hero">' + overviewMission(ctx) + overviewDecision(ctx) + '</div>'
      + C.healthSection(health)
      + overviewMetrics(ctx)
      + '<section class="projects-section"><div class="section-header"><h2>Projects at a glance</h2>' + C.route('projects', '', 'All projects ↗') + '</div>'
      + '<div class="grid g3">' + (ctx.snapshot ? ctx.snapshot.projects : []).slice(0, 6).map((p) => projectCard(ctx, p)).join('') + '</div></section>'
      + '<div class="grid overview-lower">'
      + C.route('activity', 'panel', C.head('Recent activity', C.arrow) + overviewActivity(ctx))
      + C.route('git', 'panel git-summary', C.head('Git & GitHub', C.arrow) + gitMini(ctx))
      + C.route('capacity', 'panel', C.head('Provider capacity', C.arrow) + quotaMini(ctx) + '<div class="chart-note">Native quota windows only; allocation is a separate measure.' + (isDemo(ctx) ? ' All 8 routes ↗' : '') + '</div>')
      + '</div></div>';
  }

  /* --- projects directory ---------------------------------------------------------- */
  function projects(ctx) {
    const q = (ctx.state.query || '').toLowerCase();
    const list = (ctx.snapshot ? ctx.snapshot.projects : []).filter((p) => !q || (p.name + ' ' + p.id + ' ' + (p.capability || '')).toLowerCase().includes(q));
    return '<div class="page-stack">'
      + '<div class="subhead"><span class="small">' + (ctx.snapshot ? ctx.snapshot.projects.length : 0) + ' registered project reading(s) · select a workspace' + demoLabel(ctx) + '</span>'
      + '<input type="search" data-action="project-search" aria-label="Find a project" placeholder="Find a project…" value="' + esc(ctx.state.query || '') + '"></div>'
      + ((ctx.snapshot ? ctx.snapshot.projects : []).some((p) => p.state === 'UNKNOWN' || p.freshness === 'UNKNOWN') ? '<div class="scope-note">UNKNOWN and unavailable readings describe missing source data; they are not zero or inferred progress.</div>' : '')
      + '<section class="panel"><div class="directory-list">'
      + (list.map((p) => {
        const pm = D.projectMission(p);
        const rr = D.roleReadings(p);
        return C.route('project', 'directory-row', ''
          + '<div class="directory-identity row">' + (pm.known ? C.ring(pm.accepted, pm.declared, null, pm.accepted + '/' + pm.declared) : C.ring(null, null)) + '<div><h3>' + esc(p.name) + '</h3><span class="small secondary">' + (pm.known ? pm.accepted + '/' + pm.declared + ' mission tasks accepted' : 'acceptance unmeasured') + '</span></div></div>'
          + '<div class="directory-mission"><span class="capability-secondary" title="' + esc(p.capability || 'capability unobserved') + '">' + esc(p.capability || 'capability unobserved') + '</span><div class="small muted spacer-top">' + esc(p.state) + ' · ' + C.freshnessChip(p.freshness) + '</div></div>'
          + '<div class="directory-agents"><b>' + (rr.workers.availability === 'UNAVAILABLE' ? 'workers unobserved' : rr.workers.rows.length + ' worker rows') + '</b><div class="meta">' + ((p.work.blocked || 0) > 0 ? (p.work.blocked) + ' blocker(s)' : 'no declared blocker') + '</div></div>'
          + '<div class="directory-eta"><b>' + (D.etaReadings(p).conditional ? D.etaReadings(p).conditional.range : 'ETA unobserved') + '</b><div class="meta">conditional ≠ forecast</div></div>' + C.arrow,
          { project: p.id });
      }).join('') || '<div class="empty-state">No matching projects.</div>')
      + '</div></section>'
      + (isDemo(ctx) ? demoDeliveryMap() : realDeliveryMap(ctx))
      + '</div>';
  }
  function demoDeliveryMap() {
    const d = demo();
    return '<section class="panel fill">' + C.head('Capability delivery map' + C.modeTag('demo'), '<span class="meta">Accepted tasks / declared capability scope · synthetic</span>')
      + '<div class="delivery-map">' + d.projects.map((p) => '<div class="delivery-row"><b>' + esc(p.name) + '</b>'
        + p.capabilities.map((c) => {
          const acc = c.tasks.filter((t) => t.accepted).length;
          return C.route('execution', 'cap-tile', '<b>' + esc(c.id) + ' · ' + esc(c.title) + '</b><small>' + acc + '/' + c.tasks.length + ' tasks</small>' + C.bar(acc, c.tasks.length), { project: p.id, cap: c.id });
        }).join('') + '</div>').join('') + '</div></section>';
  }
  function realDeliveryMap(ctx) {
    const withMission = (ctx.snapshot ? ctx.snapshot.projects : []).filter((p) => p.mission.availability === 'AVAILABLE');
    if (!withMission.length) {
      return C.unavailable('Mission hierarchy unavailable', 'No registered source supplies a complete rp-mission-1 population, so no capability delivery map can be drawn.', ctx.mode);
    }
    return '<section class="panel fill">' + C.head('Capability delivery map', '<span class="meta">Only where a complete mission population is declared</span>')
      + '<div class="delivery-map">' + withMission.map((p) => {
        const pm = D.projectMission(p);
        return '<div class="delivery-row"><b>' + esc(p.name) + '</b>' + (pm.known
          ? pm.capabilities.map((c) => C.route('execution', 'cap-tile', '<b>' + esc(c.id) + ' · ' + esc(c.title) + '</b><small>' + c.accepted + '/' + c.declared + ' tasks</small>' + C.bar(c.accepted, c.declared), { project: p.id, cap: c.id })).join('')
          : '<div class="scope-note">population incomplete: ' + esc(pm.reason) + '</div>') + '</div>';
      }).join('') + '</div></section>';
  }

  /* --- project workspace ----------------------------------------------------------- */
  function contextSelect(ctx, caption) {
    return '<div class="subhead"><span class="small">' + esc(caption) + ' · ' + (isDemo(ctx) ? 'synthetic scenario' : 'observed readings') + demoLabel(ctx) + '</span>'
      + '<select data-action="select-project" aria-label="Selected project">' + (ctx.snapshot ? ctx.snapshot.projects : []).map((p) => '<option value="' + esc(p.id) + '"' + (p.id === (ctx.project && ctx.project.id) ? ' selected' : '') + '>' + esc(p.name) + '</option>').join('') + '</select></div>';
  }
  function project(ctx) {
    const p = ctx.project;
    if (!p) return C.unavailable('No project selected', 'No registered project reading exists in this snapshot.', ctx.mode);
    const pm = D.projectMission(p);
    const rr = D.roleReadings(p);
    const etas = D.etaReadings(p);
    const windows = D.quotaWindows(p);
    const gitReading = p.git;
    return '<div class="page-stack">'
      + contextSelect(ctx, 'Project workspace')
      + '<div class="workspace-links">' + C.route('projectgit', 'button small', 'Git & GitHub ↗', { project: p.id })
      + C.route('coordination', 'button small', 'Coordination & Routing ↗', { project: p.id })
      + '<span class="meta">Read-only workspace · ' + esc(p.state) + ' ' + C.freshnessChip(p.freshness) + '</span></div>'
      + '<div class="grid ratio"><section class="panel metric-summary"><div><div class="eyebrow">' + esc(p.tier) + ' TIER' + demoLabel(ctx) + '</div>'
      + '<h2>' + esc(p.name) + '</h2><p class="capability-secondary" title="' + esc(p.capability || 'capability unobserved') + '">' + esc(p.capability || 'capability unobserved') + '</p>'
      + '<p>' + esc(p.stateReason || 'state derived from the owning continuation') + '</p></div>'
      + (pm.known ? C.ring(pm.accepted, pm.declared, 'lg', pm.accepted + '/' + pm.declared) : C.ring(null, null, 'lg')) + '</section>'
      + '<section class="panel"><div class="stat-grid">'
      + C.stat('Mission acceptance', pm.known ? pm.accepted + '/' + pm.declared : 'unmeasured', pm.known ? 'scoped population · not release completion' : D.clampText(pm.reason, 60))
      + C.stat('Declared progress', p.progress ? p.progress.completed + '/' + p.progress.required : 'unavailable', p.progress ? D.clampText(p.progress.label, 60) : 'no machine-readable overview counts')
      + C.stat('Work items', (p.work.active == null ? '—' : p.work.active) + ' active · ' + (p.work.blocked == null ? '—' : p.work.blocked) + ' blocked', 'waits/actionable items, not agents')
      + C.stat('ETAs', etas.conditional ? etas.conditional.range + ' conditional' : etas.wallClock ? 'forecast at ' + D.formatInZone(etas.wallClock.at, ctx.prefs.tz) : 'unobserved', 'conditional ≠ wall-clock forecast')
      + '</div></section></div>'
      + '<div class="grid detail-grid">'
      + '<section class="panel">' + C.head('Capability execution', C.route('execution', 'small', 'Open mission tree ↗', { project: p.id }))
      + (pm.known ? capList(pm) : '<div class="unavailable-note">Mission hierarchy unavailable: ' + esc(pm.reason) + '</div>')
      + (p.tasks.length ? '<div class="label-row"><span>Named overview stages (not the mission scope)</span><span>' + p.tasks.length + ' rows</span></div>'
        + '<div class="cap-list">' + p.tasks.map((t) => '<div class="cap-row"><div><b>' + esc(t.id) + ' · ' + esc(t.title) + '</b><small>stage status ' + esc(t.status) + '</small></div><span class="meta">' + esc(t.dependency || 'entry') + '</span><span></span></div>').join('') + '</div>' : '')
      + '</section>'
      + '<section class="panel">' + C.head('Workers & roles', C.chip(rr.workers.availability))
      + workersBlock(p, rr)
      + '</section></div>'
      + '<div class="grid g3 fill project-lower">'
      + '<section class="panel">' + C.head('Quality & gates', C.route('quality', 'small', 'Quality checks ↗', { project: p.id }))
      + (p.verification.length ? p.verification.slice(0, 6).map((v) => verificationCard(p.name, v, ctx.prefs.tz)).join('') + (p.verification.length > 6 ? '<p class="scope-note">' + (p.verification.length - 6) + ' more on ' + C.route('quality', 'inline-link', 'Quality checks ↗', { project: p.id }) + '.</p>' : '') : '<div class="scope-note">No structured quality-check counts are declared by this source; verification evidence stays text.</div>')
      + C.fact('Declared blockers', String(p.blockers.length))
      + C.route('decisions', 'button small spacer-top', 'Inspect decisions ↗', { project: p.id })
      + '</section>'
      + '<section class="panel">' + C.head('Coordination & routing', C.route('coordination', 'small', 'Inspect roles ↗', { project: p.id }))
      + (rr.rolesAvailable ? '<div class="row" style="flex-wrap:wrap">' + rr.byRole.filter((r) => r.assignments.length).map((r) => C.chip(r.role.replace(/_/g, ' ') + ' · ' + r.assignments.length)).join('') + '</div>'
        + '<div class="scope-note">Explicit role assignments from the coordination contract; worker counts are never roles.</div>'
        : '<div class="coord-mini"><span>Roles</span><b>unobserved</b><small>' + esc(D.clampText(rr.rolesReason, 90)) + '</small></div>')
      + (windows.length ? '<div class="spacer-top"><h3>Native quota windows</h3>' + windows.map((w) => windowRow(w, ctx.prefs.tz, p.resources)).join('') + '</div>' : '')
      + C.route('capacity', 'button small spacer-top', 'Provider details ↗')
      + '</section>'
      + '<section class="panel">' + C.head('Recent project activity', C.route('activity', 'small', 'Timeline ↗', { project: p.id }))
      + (p.events.length ? '<div class="mini-events">' + p.events.slice(0, 5).map((e) => '<div class="mini-event">' + compactEventTime(e.at, ctx.prefs.tz) + '<span><b>' + esc(e.text) + '</b><small>' + esc(e.kind) + '</small></span>' + C.glyph('•') + '</div>').join('') + '</div>'
        : '<div class="scope-note">No timestamped events are declared by this record.</div>')
      + '<div class="scope-note">Git observation: ' + (gitReading && gitReading.availability === 'AVAILABLE' ? 'attached — see Git & GitHub' : 'unavailable — no scan or fetch is performed') + '.</div>'
      + '</section></div></div>';
  }
  function capList(pm) {
    return '<div class="cap-list">' + pm.capabilities.map((c) => C.route('execution', 'cap-row', ''
      + '<div><b>' + esc(c.id) + ' · ' + esc(c.title) + '</b><small>' + (c.dependencies.length ? 'requires ' + esc(c.dependencies.join(', ')) : 'entry capability') + '</small></div>'
      + '<div>' + C.bar(c.accepted, c.declared) + '<div class="meta spacer-top">' + c.accepted + '/' + c.declared + ' accepted</div></div>'
      + '<span class="meta">' + (c.accepted === c.declared ? 'Complete' : 'In scope') + '</span>' + C.arrow,
      { project: c.__projectId, cap: c.id })).join('') + '</div>'
      + '<div class="label-row"><span>Declared states</span><span>' + Object.entries(pm.counts).filter(([, n]) => n).map(([k, n]) => n + ' ' + k).join(' · ') + '</span></div>'
      + C.segments(pm.counts);
  }
  function windowRow(w, tz, rawResources) {
    const current = w.freshness === 'FRESH';
    const source = (rawResources || []).find((r) => r && (r.pool_id || null) === (w.pool || null) && (r.window || r.kind || 'unnamed window') === (w.window || w.kind || w.name));
    const authKey = source && ['route_authorization', 'authorization', 'route'].find((key) => Object.prototype.hasOwnProperty.call(source, key));
    const authSource = authKey ? source[authKey] : null;
    const authStructured = authSource !== null && typeof authSource === 'object';
    const authValue = authSource == null ? null : typeof authSource === 'string' ? (authSource === '' ? 'declared empty' : authSource) : authStructured ? 'structured authorization record' : String(authSource);
    const authDetail = authStructured ? '<details><summary>View authorization details</summary><pre>' + esc(JSON.stringify(authSource, null, 2)) + '</pre></details>' : '';
    const quota = w.nativeRemaining != null ? D.fmtInt(w.nativeRemaining) + ' / ' + D.fmtInt(w.nativeLimit) + ' ' + esc(w.nativeUnit || '') : esc(w.planning || 'counters unobserved');
    const observed = w.observedAt ? compactEventTime(w.observedAt, tz) : 'time unobserved';
    return '<div class="window' + (current ? '' : ' historical-window') + '"><div class="row"><span>' + esc(w.name) + (w.native ? '' : ' · planning') + '</span></div>'
      + (current ? '<div class="quota-reading"><b>' + quota + '</b></div>' : '<div class="historical-reading"><b>Historical reading · not current capacity</b><span>Observed ' + observed + (w.resetsAt ? ' · reset reported ' + compactEventTime(w.resetsAt, tz) : ' · reset time unobserved') + '</span></div>')
      + (current ? (w.percent == null ? '<div class="unknown-track"></div>' : C.bar(Math.round(w.percent), 100)) : '<div class="unknown-track historical-track" aria-label="Historical reading, not current capacity"></div>')
      + '<div class="quota-facts"><span><b>Observed quota</b> · ' + (current ? 'current: ' : 'historical: ') + quota + '</span>'
      + '<span><b>Source freshness</b> · ' + esc(w.freshness) + '</span>'
      + '<span><b>Dispatch authorization</b> · ' + (authValue == null ? 'not observed in this snapshot' : esc(authValue)) + '</span>' + authDetail
      + (current && w.resetsAt ? '<span><b>Reset reported</b> · ' + compactEventTime(w.resetsAt, tz) + '</span>' : '') + '</div>'
      + '<small>' + (w.native ? 'native quota window' : 'declared planning allowance, not a native quota') + (w.pool ? ' · pool ' + esc(w.pool) : '') + '</small></div>';
  }
  function workersBlock(p, rr) {
    const w = rr.workers;
    if (w.availability === 'UNAVAILABLE' && !w.rows.length) {
      return '<div class="scope-note">Declared worker rows: UNAVAILABLE — the project declares no worker evidence. Unknown is not zero, and a worker count is not a role.</div>';
    }
    const rows = w.rows.map((r) => '<div class="review-lane"><span><b>' + esc(r.id) + (r.label ? ' · ' + esc(D.clampText(r.label, 50)) : '') + '</b>'
      + '<small>' + esc(r.state) + ' · ' + C.freshnessChip(r.freshness) + (r.ageSeconds != null ? ' · age ' + r.ageSeconds + 's' : ' · age unknown')
      + (r.modelRequested ? ' · model requested ' + esc(r.modelRequested) : '') + (r.modelObserved ? ' · observed ' + esc(r.modelObserved) : '') + '</small>'
      + '<small>' + (r.providerObserved ? 'provider observed ' + esc(r.providerObserved) : r.providerRequested ? 'provider requested ' + esc(r.providerRequested) : 'provider unobserved') + ' · a requested identity is never promoted to an observed one</small></span>'
      + C.button('Inspect ↗', 'task-dialog', 'data-worker="' + esc(r.id) + '"', 'small') + '</div>').join('');
    const countsNote = w.counts
      ? '<div class="scope-note">State totals: ' + Object.entries(w.counts).filter(([, n]) => n != null).map(([k, n]) => n + ' ' + k).join(' · ') + (Object.values(w.counts).some((n) => n == null) ? ' — partial populations keep totals unknown' : '') + '. Stale rows are declared evidence, not current activity.</div>'
      : '<div class="scope-note">State totals unknown (partial or uncounted population). Rows are the coordinator\'s own declaration, aged per row.</div>';
    return rows + countsNote;
  }

  /* --- mission execution ------------------------------------------------------------ */
  function execution(ctx) {
    const p = ctx.project;
    const pm = p ? D.projectMission(p) : { known: false, reason: 'no project selected' };
    const header = '<div class="page-stack">' + contextSelect(ctx, 'Mission execution');
    if (!pm.known) {
      return header + C.unavailable('Mission hierarchy unavailable', pm.reason + ' The named overview stages are not a mission scope; no synthetic tree is substituted.', ctx.mode)
        + '<section class="panel">' + C.head('Boundaries') + C.properties([
          ['Mission contract', 'rp-mission-1 · complete population required'],
          ['Acceptance', 'accepted===true with verified/completed state only'],
          ['Double counting', 'reviews, steps and capabilities never enter the task denominator'],
          ['Workstream scope', 'never whole-release completion'],
          ['ETA', 'conditional range only after gates clear'],
        ]) + '</section></div>';
    }
    const selected = ctx.state.cap && pm.capabilities.find((c) => c.id === ctx.state.cap) ? pm.capabilities.find((c) => c.id === ctx.state.cap) : pm.capabilities[0];
    const task = selected.tasks.find((t) => t.id === ctx.state.task) || selected.tasks.find((t) => t.state === 'running') || selected.tasks[0];
    const etas = D.etaReadings(p);
    return header
      + '<section class="panel"><div class="row spread"><div><div class="eyebrow">' + esc(p.name) + ' / ' + esc(pm.scope) + demoLabel(ctx) + '</div>'
      + '<div><h2>' + esc(p.name) + '</h2><p class="capability-secondary" title="' + esc(p.capability || pm.scope || 'capability unobserved') + '">' + esc(p.capability || pm.scope || 'capability unobserved') + '</p><div class="row spacer-top"><b>' + esc(pm.counts.verified + pm.counts.completed) + ' accepted · ' + pm.declared + ' declared</b>' + C.chip(pm.capabilities.filter((c) => c.accepted === c.declared).length + '/' + pm.capabilities.length + ' capabilities complete') + '</div></div></div>'
      + (pm.known ? C.ring(pm.accepted, pm.declared, null, pm.percent + '%') : C.ring(null, null)) + '</div>'
      + '<div class="stat-grid spacer-top">'
      + C.stat('Mission acceptance', pm.accepted + '/' + pm.declared, 'population ' + pm.populationId)
      + C.stat('Selected capability', selected.accepted + '/' + selected.declared, selected.id + ' · ' + D.percentOf(selected.accepted, selected.declared) + '%')
      + C.stat('Conditional ETA', etas.conditional ? etas.conditional.range : 'unavailable', 'gates must clear first')
      + C.stat('Wall-clock forecast', etas.wallClock ? D.formatInZone(etas.wallClock.at, ctx.prefs.tz) : 'unobserved', 'distinct from conditional ETA')
      + '</div></section>'
      + '<div class="grid execution-grid"><section class="panel">' + C.head('Project → capabilities → tasks', C.chip(isDemo(ctx) ? 'synthetic execution' : 'declared mission population'))
      + '<div id="execution-tree">' + missionTree(p, pm, selected.id, task ? task.id : null) + '</div></section>'
      + '<aside class="panel task-inspector" id="task-inspector" aria-label="Selected task details">' + (task ? taskInspector(p, pm, task) : '') + '</aside></div></div>';
  }
  function missionTree(p, pm, openCap, selectedTask) {
    return '<div class="tree">' + pm.capabilities.map((c) => {
      const open = c.id === openCap;
      return '<div class="tree-cap"><button class="tree-cap-header" data-action="select-cap" data-cap="' + esc(c.id) + '" aria-expanded="' + open + '">'
        + C.glyph(c.accepted === c.declared ? '✓' : open ? '−' : '+', c.accepted === c.declared)
        + '<span><b>' + esc(c.id) + ' · ' + esc(c.title) + '</b><small>' + c.accepted + '/' + c.declared + ' accepted' + (c.dependencies.length ? ' · requires ' + esc(c.dependencies.join(', ')) : '') + '</small></span>'
        + C.chip((D.percentOf(c.accepted, c.declared) ?? '—') + '%') + '</button>'
        + (open ? '<div class="tree-cap-body"><div class="label-row"><span>' + c.tasks.filter((t) => t.state === 'review').length + ' review(s) active · execution ≠ acceptance</span><span>' + c.tasks.length + ' declared tasks</span></div>'
          + c.tasks.map((t) => '<button class="task-row ' + (t.id === selectedTask ? 'selected' : '') + '" data-action="select-task" data-task="' + esc(t.id) + '" aria-pressed="' + (t.id === selectedTask) + '">'
            + '<span><b>' + esc(t.id) + ' ' + esc(t.title) + '</b><small>' + (t.execution ? t.execution.completed + '/' + t.execution.required + ' execution steps' : 'execution unobserved') + '</small></span>'
            + C.chip(t.state, t.accepted)
            + (t.execution ? C.bar(t.execution.completed, t.execution.required) : '<div class="unknown-track"></div>')
            + '<span class="mono">' + (t.workers.length ? esc(t.workers.join(',')) : '—') + '</span></button>').join('')
          + '<div class="scope-note">Capability progress counts accepted tasks only; task bars show execution steps. Reviews, steps and capabilities never enter the task denominator.</div></div>' : '')
        + '</div>';
    }).join('') + '</div>';
  }
  function taskInspector(p, pm, t) {
    const accepted = t.accepted && D.ACCEPTING_STATES.includes(t.state);
    return '<div class="eyebrow">SELECTED TASK / ' + esc(t.id) + '</div><h2>' + esc(t.title) + '</h2>'
      + '<div class="row">' + C.chip(t.state, true) + '<span class="meta">execution ≠ acceptance</span></div>'
      + '<div class="metric-summary"><div>' + (t.execution ? '<div class="number">' + t.execution.completed + '/' + t.execution.required + '</div>' : '<div class="number">—</div>') + '<div class="meta">execution steps complete</div></div>'
      + (t.execution ? C.ring(t.execution.completed, t.execution.required) : C.ring(null, null)) + '</div>'
      + (t.execution ? '<div class="step-matrix" role="img" aria-label="' + t.execution.completed + ' of ' + t.execution.required + ' execution steps">' + Array.from({ length: Math.min(10, t.execution.required) }, (_, i) => '<i class="' + (i < Math.round(t.execution.completed / t.execution.required * 10) ? 'done' : '') + '"></i>').join('') + '</div>' : '<div class="unknown-track"></div>')
      + C.fact('State', t.state)
      + C.fact('Acceptance', accepted ? 'accepted (declared)' : 'not accepted')
      + C.fact('Assigned workers', t.workers.length ? t.workers.join(', ') + ' (ids; roles come from the coordination contract)' : 'none declared')
      + C.fact('Independent reviews', t.reviews.length ? t.reviews.map((r) => r.id + ' ' + r.state).join(', ') : 'none declared')
      + C.fact('Gates', t.gates.length ? t.gates.map((g) => g.id + ' ' + g.state).join(', ') : 'none declared')
      + C.fact('Dependencies', t.dependencies.length ? t.dependencies.join(', ') : 'entry task')
      + '<div class="mini-gates">'
      + '<div class="mini-gate"><span>Execution</span><b>' + (t.execution ? (t.execution.completed === t.execution.required ? 'complete' : t.execution.completed + '/' + t.execution.required) : 'unobserved') + '</b></div>'
      + '<div class="mini-gate"><span>Independent review</span><b>' + (t.reviews.length ? 'declared' : 'none declared') + '</b></div>'
      + '<div class="mini-gate"><span>Acceptance gate</span><b>' + (accepted ? 'accepted' : 'pending / not accepted') + '</b></div></div>'
      + C.button('Inspect task & gates ↗', 'task-dialog', 'data-task="' + esc(t.id) + '"', 'button spacer-top');
  }

  /* --- quality ---------------------------------------------------------------------- */
  function quality(ctx) {
    const filter = ctx.state.qualityProject || 'all';
    const list = (ctx.snapshot ? ctx.snapshot.projects : []).filter((p) => filter === 'all' || p.id === filter);
    if (isDemo(ctx)) {
      const d = demo();
      const qs = d.quality.filter((q) => filter === 'all' || q.project === filter);
      const passed = qs.reduce((s, q) => s + q.passed, 0), failed = qs.reduce((s, q) => s + q.failed, 0);
      const nameOf = (id) => d.projects.find((x) => x.id === id).name;
      return '<div class="page-stack"><div class="subhead"><span class="small">Tests, independent reviews and acceptance gates' + demoLabel(ctx) + '</span>'
        + '<select data-action="quality-filter" aria-label="Quality project filter"><option value="all">All projects</option>'
        + d.projects.map((p) => '<option value="' + esc(p.id) + '"' + (filter === p.id ? ' selected' : '') + '>' + esc(p.name) + '</option>').join('') + '</select></div>'
        + '<div class="grid g4 metrics">'
        + [[passed, passed + failed, 'Checks passed', passed + ' passed · ' + failed + ' failed cases'],
          [18, 20, 'Reviews complete', '18 passed / 2 active (synthetic)'],
          [18, 36, 'Tasks accepted', 'scoped synthetic population'],
          [0, 2, 'Human decisions', '2 pending · 0 resolved']].map(([n, dd, a, b]) => '<section class="panel">' + C.ring(n, dd) + '<div><div class="metric-reading">' + esc(a) + '</div><div class="metric-caption">' + esc(b) + '</div></div></section>').join('')
        + '</div>'
        + '<div class="grid wide-left"><section class="panel">' + C.head('Latest synthetic check suites', C.chip(failed + ' failed cases'))
        + '<div class="table-wrap"><table class="table"><thead><tr><th>Project / suite</th><th>Passed</th><th>Failed</th><th>Distribution</th></tr></thead><tbody>'
        + qs.map((q) => '<tr><td><b>' + esc(nameOf(q.project)) + '</b><small>' + esc(q.suite) + '</small></td><td class="number-cell">' + q.passed + '</td><td class="number-cell">' + q.failed + '</td><td>' + C.segments({ verified: q.passed, blocked: q.failed }) + '<small>' + (q.passed + q.failed) + ' cases</small></td></tr>').join('')
        + '</tbody></table></div><div class="scope-note">Test cases are a separate population: passing one never completes a task or approves a release.</div></section>'
        + '<section class="panel">' + C.head('Independent review queue', C.chip('2 active'))
        + d.agents.filter((a) => a.role === 'independent_reviewer').map((a) => '<div class="review-lane"><span><b>' + esc(a.task) + ' · independent review</b><small>' + esc(nameOf(a.project)) + ' · ' + esc(a.id) + ' · ' + esc(global.MCFixture.providerById(a.provider).name) + '</small><small>execution submitted · acceptance pending</small></span>' + C.button('Inspect', 'task-dialog', 'data-task="' + esc(a.task) + '"', 'small') + '</div>').join('')
        + '<div class="spacer-top"><h3>Global review records</h3><div class="quality-matrix" role="img" aria-label="18 passed synthetic reviews, 2 in progress">' + '<i></i>'.repeat(18) + '<i class="pending"></i>'.repeat(2) + '</div><div class="meta">Solid = passed · outline = in progress · 20 records</div></div></section></div>'
        + '<section class="panel fill">' + C.head('Acceptance gates', '<span class="meta">No release permission exists in this UI</span>')
        + '<div class="quality-steps">' + [['!', 'Check cases', '6 failing cases in current work'], ['◇', 'Fresh reviews', '2 independent reviews active'], ['□', 'Human decisions', '2 scenario decisions pending'], ['□', 'Release governance', 'not granted by any page here']].map(([s, a, b]) => '<div class="quality-step">' + C.glyph(s) + '<b>' + esc(a) + '</b><small>' + esc(b) + '</small></div>').join('') + '</div></section></div>';
    }
    /* REAL: structured quality counts are not part of the frozen contract. The one count
       that IS declared is the mission contract's own review/gate record population: a
       compact per-state summary over validated rows only. States are clamped source
       strings and may be spelled like inherited Object properties (constructor, __proto__,
       toString…), so the accumulator is a Map — such a state is a legitimate own value and
       is kept verbatim and counted. The summary states its COVERAGE before any number: a
       zero is established only when every selected project supplies a complete, FRESH,
       AVAILABLE reading and even then only over that validated population; a selection
       that is PARTIAL, STALE, undateable or UNAVAILABLE anywhere makes a positive count a
       lower bound and a zero merely unestablished. Records a per-task show bound keeps out
       of the lists are still counted here and their number is disclosed. Verification prose
       never feeds this count, and with no validated mission reading in the selection the
       summary is unavailable, never zero. */
    const bump = (map, key, n) => map.set(key, (map.get(key) || 0) + n);
    /* a reading that validates no rows is named by its own availability vocabulary */
    const wordOf = (reading) => (reading && (reading.availability === 'REFUSED' || reading.availability === 'SYNTHETIC') ? reading.availability : 'UNAVAILABLE');
    const recordStates = new Map();
    const outside = new Map();
    let validatedCount = 0, completeCount = 0, recordTotal = 0, boundDropped = 0;
    for (const p of list) {
      const reading = p.mission || null;
      const m = reading && reading.mission ? reading.mission : null;
      if (!m) { bump(outside, wordOf(reading), 1); continue; }
      validatedCount++;
      /* complete = AVAILABLE + the source declares the population complete + FRESH */
      const qualification = reading.availability !== 'AVAILABLE' ? 'PARTIAL'
        : m.freshness === 'STALE' ? 'STALE'
        : m.freshness === 'FRESH' ? (m.complete === true ? null : 'INCOMPLETE')
        : 'UNKNOWN freshness';
      if (qualification == null) completeCount++;
      else bump(outside, qualification, 1);
      for (const c of m.capabilities) for (const t of c.tasks) {
        /* full tallies arrive from the domain: rows past a show bound are counted, not lost */
        for (const [state, n] of (t.reviewStates || []).concat(t.gateStates || [])) bump(recordStates, state, n);
        recordTotal += (t.reviewTotal | 0) + (t.gateTotal | 0);
        boundDropped += (t.reviewDropped | 0) + (t.gateDropped | 0);
      }
    }
    const byCountThenName = (a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0);
    const outsideText = [...outside.entries()].sort(byCountThenName).map(([s, n]) => esc(n + ' ' + s)).join(' · ');
    const stateText = [...recordStates.entries()].sort(byCountThenName).map(([s, n]) => esc(n + ' ' + s)).join(' · ');
    /* every selected project complete → a zero total is established; anything less → a
       zero is only the validated subset's zero and a positive count is a lower bound */
    const established = list.length > 0 && completeCount === list.length;
    const countPhrase = recordTotal === 0
      ? (established ? '0 declared records over the validated populations — an established zero'
        : '0 records in the validated subset — not an established zero: coverage incomplete')
      : (established ? recordTotal + ' records over the validated populations'
        : recordTotal + ' records in the validated subset — a lower bound: coverage incomplete');
    const recordSummary = validatedCount === 0
      ? '<div class="scope-note">Mission review/gate records by state: unavailable — no selected source supplies a validated mission reading, so no record count exists. Absence is not a zero.</div>'
      : '<div class="scope-note">Mission review/gate records by state (validated rows only, per the mission contract): '
        + 'coverage: ' + validatedCount + ' of ' + list.length + ' selected projects validated'
        + (outside.size ? ' · outside the complete population: ' + outsideText : '')
        + ' · ' + countPhrase
        + (boundDropped > 0 ? ' · ' + boundDropped + ' validated record(s) beyond the per-task display bound are counted here but not itemised' : '')
        + (stateText ? ' · states: ' + stateText : '')
        + '.</div>';
    return '<div class="page-stack">'
      + C.observedNotice('<b>REAL / OBSERVED.</b> The frozen live contract supplies no structured quality-check counts. Verification evidence below is the owning records\' own text, never re-labelled as passed tests or reviews; no count is inferred from prose.')
      + '<div class="grid wide-left"><section class="panel">' + C.head('Declared verification evidence')
      + (list.flatMap((p) => p.verification.map((v) => verificationCard(p.name, v, ctx.prefs.tz))).join('') || '<div class="scope-note">No verification evidence is declared by the selected source(s).</div>')
      + '</section>'
      + '<section class="panel">' + C.head('Declared blockers & reviews')
      + (list.flatMap((p) => p.blockers.map((b) => '<div class="review-lane"><span><b>' + esc(conciseBlockerTitle(b.detail)) + '</b><small>' + esc(p.name) + ' · ' + esc(blockerKindLabel(b.kind)) + '</small></span>' + C.button('Inspect', 'decision-dialog', 'data-project="' + esc(p.id) + '"', 'small') + '</div>')).join('') || '<div class="scope-note">No blockers are declared by the selected source(s).</div>')
      + recordSummary + '</section></div>'
      + '<section class="panel">' + C.head('Boundaries') + C.properties([
          ['Structured check counts', 'unavailable in this contract'],
          ['Verification rows', 'bounded text from the owning record'],
          ['Generic verification prose', 'never counted as a passing check'],
          ['Mission acceptance', 'separate population (mission contract)'],
          ['Release qualification', 'not claimed by any page'],
        ]) + '</section></div>';
  }

  /* --- activity --------------------------------------------------------------------- */
  function activity(ctx) {
    const projectFilter = ctx.state.activityProject || 'all';
    const typeFilter = ctx.state.activityType || 'all';
    if (isDemo(ctx)) {
      const d = demo();
      const events = d.events.filter((e) => (projectFilter === 'all' || e.project === projectFilter) && (typeFilter === 'all' || e.type === typeFilter));
      const load = d.historyTimes.map((_, i) => d.providers.reduce((s, p) => s + p.history[i], 0));
      const cumulative = d.throughput.map((_, i) => d.throughput.slice(0, i + 1).reduce((a, b) => a + b, 0));
      const maxSpan = Math.max(...cumulative);
      return '<div class="page-stack"><div class="subhead"><span class="small">Meaningful scenario events · fixed demo clock 14:32 UTC' + demoLabel(ctx) + '</span>'
        + '<div class="filter-row"><select data-action="activity-project" aria-label="Activity project"><option value="all">All projects</option>'
        + d.projects.map((p) => '<option value="' + esc(p.id) + '"' + (projectFilter === p.id ? ' selected' : '') + '>' + esc(p.name) + '</option>').join('') + '</select>'
        + '<select data-action="activity-type" aria-label="Activity event type">' + [['all', 'All events'], ['check', 'Checks'], ['review', 'Reviews'], ['worker', 'Workers'], ['decision', 'Decisions']].map(([id, t]) => '<option value="' + id + '"' + (typeFilter === id ? ' selected' : '') + '>' + t + '</option>').join('') + '</select></div></div>'
        + '<div class="grid wide-left fill"><section class="panel">' + C.head('Activity timeline', C.chip(events.length + ' selected events'))
        + '<div class="timeline-list">' + (events.map((e) => '<div class="timeline-entry">' + compactEventTime(e.time, ctx.prefs.tz) + C.glyph(e.type === 'decision' ? '!' : e.type === 'review' ? '◇' : '•') + '<span><b tabindex="0" title="' + esc(e.title) + '">' + esc(e.title) + '</b><small>' + esc(d.projects.find((x) => x.id === e.project).name) + ' · ' + esc(e.detail) + '</small></span>' + C.chip(e.type) + '</div>').join('') || '<div class="empty-state">No matching synthetic events.</div>') + '</div></section>'
        + '<div class="page-stack"><section class="panel">' + C.head('Accepted-task throughput', '<span class="meta">Global demo · 10-minute bins</span>')
        + '<div class="number">18 <small>accepted tasks</small></div><div class="spacer-top">' + C.histogram(d.throughput, d.historyTimes) + '</div>'
        + '<div class="scope-note">Six bins from 13:32–14:32; counts reconcile to declared acceptance timestamps in the fixture.</div></section>'
        + '<section class="panel">' + C.head('Mission acceptance curve', '<span class="meta">cumulative · synthetic</span>')
        + '<div class="spark" aria-label="cumulative accepted synthetic tasks">' + '' + '</div>'
        + '<div class="chart-ticks"><span>13:42</span><span>' + maxSpan + ' / 36 accepted</span><span>14:32</span></div>'
        + '<div class="track thick spacer-top"><i style="width:' + (maxSpan / 36 * 100) + '%"></i></div></section>'
        + '<section class="panel">' + C.head('Agent allocation history', '<span class="meta">not account load</span>')
        + C.histogram(load, d.historyTimes)
        + '<div class="scope-note">Allocated / 12 declared slots. Current snapshot: 8 agents including the coordinator.</div></section></div></div></div>';
    }
    const events = allEvents(ctx).filter((e) => (projectFilter === 'all' || e.project === projectFilter));
    return '<div class="page-stack">'
      + '<div class="subhead"><span class="small">Only events a durable record can date · newest first</span>'
      + '<div class="filter-row"><select data-action="activity-project" aria-label="Activity project"><option value="all">All projects</option>'
      + (ctx.snapshot ? ctx.snapshot.projects : []).map((p) => '<option value="' + esc(p.id) + '"' + (projectFilter === p.id ? ' selected' : '') + '>' + esc(p.name) + '</option>').join('') + '</select></div></div>'
      + '<section class="panel activity-timeline">' + C.head('Observed checkpoint sequence', C.chip(events.length + ' events'))
      + '<div class="timeline-list">' + (events.map((e) => '<div class="timeline-entry">' + compactEventTime(e.at, ctx.prefs.tz) + C.glyph('□') + '<span><b tabindex="0" title="' + esc(e.text) + '">' + esc(e.text) + '</b><small>' + esc(e.project) + ' · ' + esc(e.kind) + '</small></span></div>').join('') || '<div class="empty-state">No timestamped events are declared.</div>') + '</div></section>'
      + '<details class="timeline-method"><summary>How this timeline is built</summary><span>Each record supplies its own dated fields; events are sorted newest first. State changes are not events. Throughput history is unavailable in this contract. Times use ' + esc(ctx.prefs.tz) + ' for display; source timestamps are unchanged.</span></details></div>';
  }

  /* --- capacity ---------------------------------------------------------------------- */
  function capacity(ctx) {
    if (isDemo(ctx)) {
      const d = demo();
      const sel = d.providers.find((p) => p.id === (ctx.state.provider || 'glm')) || d.providers[2];
      const dispatches = sel.success + sel.blocked + sel.failed + sel.inflight;
      return '<div class="page-stack"><div class="subhead"><span class="small">8 represented routes · readiness and usage below are synthetic' + demoLabel(ctx) + '</span>' + C.chip('Not actual qualification or admission') + '</div>'
        + '<div class="grid capacity-layout"><section class="panel">' + C.head('Provider / client routes', '<span class="meta">Select for model and quota details ↗</span>')
        + '<div role="group" aria-label="Select provider route">' + d.providers.map((v) => '<button class="provider-select ' + (v.id === sel.id ? 'selected' : '') + '" data-action="select-provider" data-provider="' + esc(v.id) + '" aria-pressed="' + (v.id === sel.id) + '"><span><b>' + esc(v.name) + '</b><small>' + esc(v.vendor) + '</small></span><span>' + esc(v.role) + '<small>' + (v.id === 'claude' ? 'Excluded · no inference' : 'Illustrative / not qualified') + '</small></span><span class="meta">' + (v.slots ? v.active + '/' + v.slots : 'Off') + '</span></button>').join('') + '</div>'
        + '<div class="scope-note">Active / declared slots is an allocation measure, never a combined native quota. No listed route is activated by this UI.</div></section>'
        + '<section class="panel provider-detail" id="provider-detail">' + demoProviderDetail(sel, dispatches) + '</section></div>'
        + '<div class="grid g3 fill"><section class="panel provider-history">' + C.head('Selected route allocation', C.chip(sel.name)) + '<div id="provider-history">' + C.histogram(sel.history, d.historyTimes) + '</div><div class="chart-note">Six synthetic snapshots · allocated slots, not token throughput.</div></section>'
        + '<section class="panel" id="provider-outcomes">' + C.head('Selected route requests', C.chip(dispatches + ' dispatched')) + requestOutcomes(sel, dispatches) + '</section>'
        + '<section class="panel">' + C.head('Global request breakdown', '<span class="meta">synthetic calls · not tasks</span>')
        + '<div class="number">' + d.providers.reduce((s, v) => s + v.success + v.blocked + v.failed + v.inflight, 0) + ' <small>requests</small></div>'
        + '<div class="outcome-bars">' + d.providers.filter((v) => v.success + v.blocked + v.failed + v.inflight > 0).map((v) => '<div class="outcome-row"><span>' + esc(v.name) + '</span>' + C.bar(v.success + v.blocked + v.failed + v.inflight, 18) + '<b>' + (v.success + v.blocked + v.failed + v.inflight) + '</b></div>').join('') + '</div>'
        + '<div class="chart-note">Max route = 18 calls. Not a quota comparison.</div></section></div></div>';
    }
    /* REAL: the eight-route vocabulary without assumed identities or qualification. */
    const windowsByProject = (ctx.snapshot ? ctx.snapshot.projects : []).map((p) => ({ p, windows: D.quotaWindows(p) }));
    const anyWindows = windowsByProject.some((x) => x.windows.length);
    const ws = workerSummary(ctx);
    return '<div class="page-stack">'
      + C.observedNotice('<b>REAL / OBSERVED.</b> Route vocabulary and native quota readings are shown from this snapshot.')
      + '<details class="capacity-explanation"><summary>Route vocabulary and reading boundaries</summary><p>Names below are this pack\'s routing vocabulary, not observations. Provider identity is not assumed from pool ids; no route is qualified by appearing here; historical samples are not dispatch admission. Quota readings belong to their source pool and freshness.</p></details>'
      + '<div class="grid capacity-layout"><section class="panel">' + C.head('Eight-route vocabulary', '<span class="meta">visibility entries · no qualification claimed</span>')
      + '<p class="route-note">Identity is not assumed and qualification is not claimed for vocabulary entries.</p>'
      + '<div role="group" aria-label="Route vocabulary">' + D.ROUTE_VOCABULARY.map((id) => { const names = { codex: 'Codex', claude: 'Claude', glm: 'GLM', vendor_d: 'Vendor D', vendor_g: 'Vendor G', vendor_x: 'Vendor X', kimi: 'Kimi', qwen: 'Qwen' }; return '<div class="provider-select" aria-label="route ' + esc(id) + '"><span><b>' + names[id] + '</b><small>' + esc(id) + '</small></span><span>no quota observation attached<small>observation state: not observed</small></span><span class="meta">—</span></div>'; }).join('') + '</div>'
      + '<div class="scope-note">Observed native windows (when a source publishes them) are listed separately below with their own pool attribution.</div>'
      + '</section><section class="panel provider-detail">' + C.head('Declared worker readings', C.chip(ws.availability.AVAILABLE + ' available'))
      + C.fact('Worker readings', ws.availability.AVAILABLE + ' available · ' + ws.availability.PARTIAL + ' partial · ' + ws.availability.UNAVAILABLE + ' unavailable')
      + C.fact('Declared rows', String(ws.rows))
      + C.fact('Running total', ws.runningKnown ? String(ws.running) : 'unknown — a partial population is not counted')
      + C.fact('Roles', 'unobserved without the coordination contract — a worker count is never a role')
      + '<div class="scope-note">Stale worker rows are declared evidence, not current activity; freshness is per row on the Project Workspace page.</div></section></div>'
      + (anyWindows ? '<section class="panel">' + C.head('Observed native quota windows', '<span class="meta">each window its own reading · never summed across pools</span>')
        + windowsByProject.map(({ p, windows }) => windows.length ? '<h3>' + esc(p.name) + '</h3>' + windows.map((w) => windowRow(w, ctx.prefs.tz, p.resources)).join('') : '').join('')
        + '<div class="scope-note">Native windows keep their own denominators and freshness verdicts; allocation is a different measure and is never rendered as quota.</div></section>' : '')
      + '<details class="capacity-explanation"><summary>Allocation & utilization unavailable</summary><p>No allocation or utilization contract exists in the frozen live snapshot: active/declared slots, token totals and request outcomes are not established, and none are invented here.</p></details>'
      + '</div>';
  }
  function demoProviderDetail(p, dispatches) {
    const tasks = global.MCFixture.DEMO.agents.filter((a) => a.provider === p.id && a.task).map((a) => a.task);
    return '<div class="provider-heading"><div><div class="eyebrow">' + esc(p.vendor) + ' / SYNTHETIC ROUTE</div><h2>' + esc(p.name) + '</h2>' + C.chip(p.id === 'claude' ? 'Excluded' : p.active ? 'Simulated active' : 'Simulated standby') + '</div>'
      + '<div class="ring-stack">' + (p.slots ? C.ring(p.active, p.slots, 'lg') : C.ring(null, null, 'lg', 'Off')) + '<span class="meta">' + (p.slots ? p.active + '/' + p.slots + ' slots allocated' : 'Excluded route') + '</span></div></div>'
      + C.properties([['Scenario model alias', p.model || 'No model in use'], ['Observed remote model', 'No inference in this UI'], ['Client', p.client], ['Route', p.route], ['Qualification', 'Illustrative · not qualified'], ['Effort', p.effort || 'Not applicable']])
      + '<div class="spacer-top"><h3>Separate quota / planning windows</h3><div class="window-grid">'
      + (p.windows.map((w) => '<div class="window"><div class="row"><span>' + esc(w.name) + '</span><b>' + D.fmtInt(w.remaining) + ' / ' + D.fmtInt(w.total) + ' ' + esc(w.unit) + '</b></div>' + C.bar(w.remaining, w.total)
        + '<small>' + (w.native ? 'Native-shaped quota · synthetic values' : 'Illustrative planning allowance · not claimed native quota') + '<br>' + D.fmtInt(w.total - w.remaining) + ' ' + esc(w.unit) + ' used · reset ' + esc(w.reset) + '</small></div>').join('')
        || '<div class="scope-note">' + (p.id === 'claude' ? 'Excluded route: no quota inferred.' : p.memory ? 'Local scenario: 14 / 24 GiB working memory; not a cloud quota.' : 'No quota modeled.') + '</div>')
      + '</div></div>'
      + C.properties([['Tokens · input / output', D.fmtInt(p.input) + ' / ' + D.fmtInt(p.output)], ['Mean completed duration', p.duration == null ? 'Not applicable' : p.duration + 's · synthetic'], ['First-token latency', p.latency == null ? 'Not applicable' : p.latency + 's · synthetic'], ['Associated tasks', tasks.join(', ') || (p.id === 'codex' ? 'Mission coordination' : 'None in scenario')]])
      + '<div class="chart-note">' + dispatches + ' scenario requests. Route, client, vendor and model identity are separate fields. No dispatch is performed.</div>';
  }
  function requestOutcomes(p, n) {
    if (n === 0) return '<div class="observed-notice spacer-top"><b>0 requests in this synthetic scenario.</b><p class="scope-note">An established zero; no composition or percentage is drawn over a zero denominator.</p></div>';
    return '<div class="outcome-bars">' + [['Successful', p.success], ['In flight', p.inflight], ['Blocked', p.blocked], ['Failed', p.failed]].map(([a, b]) => '<div class="outcome-row"><span>' + esc(a) + '</span>' + C.bar(b, n) + '<b>' + b + '</b></div>').join('') + '</div>'
      + '<div class="chart-note">Completed, in-flight, admission-blocked and failed are disjoint request outcomes.</div>';
  }

  /* --- decisions --------------------------------------------------------------------- */
  function decisions(ctx) {
    if (isDemo(ctx)) {
      const d = demo();
      return '<div class="page-stack"><section class="panel"><div class="stat-grid">'
        + C.stat('Pending decisions', '2', 'Both require founder review'), C.stat('Blocked tasks', '2', 'Not all project work is stopped'), C.stat('Approvals in this UI', '0', 'No approval action exists'), C.stat('Forecast impact', 'Conditional', 'Wait time is not bounded')
        + '</div></section>'
        + '<div class="grid g2">' + d.decisions.map((dec) => '<section class="panel decision-card"><div class="row spread"><div class="eyebrow">' + esc(dec.id) + ' / ' + esc(d.projects.find((x) => x.id === dec.project).name) + '</div>' + C.chip(dec.state, true) + '</div>'
          + '<h2>' + esc(dec.title) + '</h2><p class="small secondary">' + esc(dec.impact) + '</p>'
          + '<div class="dependency"><b>' + esc(dec.task) + '</b><span>→</span><b>Founder decision</b><span>→</span><b>Next gate</b></div>'
          + C.fact('Owner / age', dec.owner + ' · ' + dec.age) + C.fact('Next', dec.next)
          + C.button('Review scenario options ↗', 'decision-dialog', 'data-decision="' + esc(dec.id) + '"', 'button spacer-top') + '</section>').join('') + '</div>'
        + '<section class="panel">' + C.head('Governance boundaries')
        + C.observedNotice('All decisions here are synthetic examples. Buttons inspect options; they do not approve work, change records, route models, publish or grant release permission.') + '</section></div>';
    }
    const gated = (ctx.snapshot ? ctx.snapshot.projects : []).filter((p) => p.blockers.length || p.state === 'BLOCKED_ON_HUMAN');
    return '<div class="page-stack">'
      + C.observedNotice('<b>REAL / OBSERVED.</b> Human gates below are declared blockers in owning continuation records. This page inspects them only: no approve, dispatch or cancel control exists, and resolving a gate happens in the record\'s own governance, never here.')
      + '<section class="panel"><div class="stat-grid">'
      + C.stat('Projects with declared gates', String(gated.length), 'inspection only')
      + C.stat('Declared blockers', String(gated.reduce((s, p) => s + p.blockers.length, 0)))
      + C.stat('Approvals in this UI', '0', 'no approval action exists')
      + C.stat('Decision ledger', 'owned by continuations', 'not edited by this UI')
      + '</div></section>'
      + (gated.length ? '<div class="grid g2">' + gated.flatMap((p) => (p.blockers.length ? p.blockers : [{ kind: 'blocker', detail: p.stateReason || 'blocked on human', blocks: [] }]).map((b) => {
        const fullText = String(b.detail || p.stateReason || 'blocked on human');
        const title = conciseBlockerTitle(fullText);
        return '<section class="panel decision-card"><div class="row spread"><div><div class="eyebrow">' + esc(p.name) + '</div><div class="small secondary">' + esc(blockerKindLabel(b.kind)) + '</div></div>' + C.freshnessChip(p.freshness) + '</div>'
        + '<h2>' + esc(title) + '</h2>'
        + (fullText === title ? '' : '<details class="blocker-detail"' + (fullText.length <= 160 ? ' open' : '') + '><summary>Full declared blocker</summary><p>' + esc(fullText) + '</p></details>')
        + (b.blocks && b.blocks.length ? '<div class="dependency"><b>' + esc(b.blocks.join(', ')) + '</b><span>→</span><b>Owning record</b><span>→</span><b>Human decision</b></div>' : '')
        + C.fact('Blocks', blockerKindLabel(b.kind))
        + C.fact('Next declared action', p.nextAction || 'No authorized next action is declared')
        + C.button('Inspect declared gate ↗', 'decision-dialog', 'data-project="' + esc(p.id) + '"', 'button spacer-top') + '</section>';
      })) .join('') + '</div>' : '<section class="panel"><b>No authorized next action is declared</b></section>')
      + '</div>';
  }

  /* --- git --------------------------------------------------------------------------- */
  function gitPage(ctx, projectLocal) {
    const scope = projectLocal ? (ctx.project ? ctx.project.id : null) : (ctx.state.gitScope || 'all');
    const sources = (ctx.snapshot ? ctx.snapshot.projects : []).filter((p) => !scope || scope === 'all' || p.id === scope);
    const attached = sources.filter((p) => p.git && (p.git.availability === 'AVAILABLE' || p.git.availability === 'PARTIAL') && p.git.git);
    /* The displayed range comes from the OBSERVED readings themselves: each contract's own
       observed_at (or newest observed day) ends a rolling 365-day window that starts 364
       days earlier. There is no hardcoded 2025/2026 demo calendar in REAL. Readings whose
       windows disagree are disclosed, never silently merged as one window. */
    const ends = gitWindowEnds(attached).filter(Boolean).sort();
    const derivedRange = ends.length
      ? { start: new Date(+new Date(ends[0] + 'T00:00:00Z') - 364 * 86400000).toISOString().slice(0, 10), end: ends[ends.length - 1] }
      : null;
    const windowsDiffer = new Set(ends).size > 1;
    const range = isDemo(ctx) ? demo().git : (derivedRange || { start: null, end: null });
    const rangeValid = !!(range && range.start && range.end);
    const header = '<div class="page-stack">' + (projectLocal ? contextSelect(ctx, 'Project Git & GitHub') : '')
      + '<div class="subhead"><div><b>' + (projectLocal ? (ctx.project ? esc(ctx.project.name) : 'Project') : 'Comparable repository activity') + '</b>'
      + '<div class="meta">Rolling 365 days · ' + (rangeValid ? range.start + ' → ' + range.end + ' · from the observations\' own moments' : 'observation window not established from this data') + ' · committed-at UTC' + (isDemo(ctx) ? ' · synthetic' : '') + '</div></div>'
      + (projectLocal ? C.route('project', 'button small', 'Project workspace ↗', { project: scope }) : '<select data-action="git-scope" aria-label="Git repository scope"><option value="all">All observed repositories</option>'
        + (ctx.snapshot ? ctx.snapshot.projects : []).map((p) => '<option value="' + esc(p.id) + '"' + (scope === p.id ? ' selected' : '') + '>' + esc(p.name) + '</option>').join('') + '</select>') + '</div>';
    if (!attached.length) {
      return header + C.unavailable('Git telemetry unavailable', 'No authorized Git observation contract is attached for this scope. No fetch, repository scan, token access or private/public history mapping has been performed, and a missing remote is not a zero count.', ctx.mode)
        + '<section class="panel">' + C.head('Comparison boundaries') + C.properties([
            ['Local history', 'unobserved · not zero commits'], ['Remote repository history', 'unobserved · not profile contributions'],
            ['Comparable branch refs', 'not established'], ['Ahead / behind', 'unavailable'],
            ['Unpublished work', 'never inferred from total subtraction'], ['Public sanitized history', 'not directly comparable to private SHAs'],
            ['Second authority', 'none — this UI adds no event store'],
          ]) + '</section></div>';
    }
    const mergeDaily = (pick) => {
      const out = {};
      for (const p of attached) {
        const side = pick(p.git.git);
        if (!side || !side.daily) return null; /* one unobserved side means NO aggregate, not a zero aggregate */
        for (const [day, count] of Object.entries(side.daily)) out[day] = D.addExact(out[day] || 0, count) ?? null;
      }
      return out;
    };
    const localDaily = mergeDaily((g) => g.local);
    const remoteDaily = mergeDaily((g) => g.remote);
    const allComparable = attached.every((p) => p.git.git.comparable && p.git.git.remote);
    let ahead = 0, behind = 0;
    if (allComparable) for (const p of attached) { ahead = D.addExact(ahead, p.git.git.ahead) ?? ahead; behind = D.addExact(behind, p.git.git.behind) ?? behind; }
    const scopeNote = attached.length < sources.length
      ? '<div class="scope-note">This aggregate covers ' + attached.length + ' of the ' + sources.length + ' project(s) in the selected scope: only repositories with an attached Git observation. It is a subset reading, never presented as the full selected scope.</div>'
      : '';
    const windowNote = windowsDiffer
      ? '<div class="scope-note">The attached observations end on different days (' + ends.join(', ') + '), so this view spans their union; day-by-day comparisons across different observation windows are not asserted.</div>'
      : '';
    const localPanel = localDaily && rangeValid
      ? C.heatmap('local', localDaily, range.start, range.end, { title: 'Local Git', unit: 'commits' })
      : C.unavailable('Local daily counts unavailable', 'No complete observed daily series is attached for every repository in this scope, so no local heatmap is drawn — an unobserved series is not a zero series.', ctx.mode);
    const hasComparableRemote = attached.some((p) => p.git.git.remote && p.git.git.comparable);
    const remotePanel = hasComparableRemote
      ? '<section class="panel unavailable-note">Remote observation present — no remote count is rendered; public and private histories are separate lineages.</section>'
      : '<section class="panel unavailable-note"><b>No comparable remote observation</b> — public and private histories are separate lineages and are never compared by commit count</section>';
    return header + scopeNote + windowNote
      + '<div class="git-comparison">'
      + localPanel
      + remotePanel
      + '</div>'
      + '<div class="grid ratio"><section class="panel">' + C.head('Repository synchronization', '<span class="meta">declared lineage only</span>')
      + '<div class="git-repos">' + attached.map((p) => {
        const g = p.git.git;
        const rel = g.comparable && g.remote ? { ahead: g.ahead, behind: g.behind } : null;
        if (!projectLocal && attached.length > 1) {
          return '<div class="git-repo compact-repo"><div class="row spread"><h3>' + esc(p.name) + '</h3>' + C.chip(rel ? (rel.behind ? 'Diverged' : 'Local work ahead') : 'Remote not comparable') + '</div>'
            + '<div class="repo-summary"><span>' + esc(g.local.branch || 'branch unobserved') + '</span><b>' + (rel ? rel.ahead + ' ahead · ' + rel.behind + ' behind' : 'ahead/behind unavailable') + '</b>'
            + '<span>' + D.fmtInt(g.local.total) + ' local · ' + (g.remote ? 'remote observation present' : 'remote unobserved') + ' · 365d</span></div>'
            + C.route('projectgit', 'button small', 'Project Git detail ↗', { project: p.id }) + '</div>';
        }
        return '<div class="git-repo"><div class="row spread"><h3>' + esc(p.name) + '</h3>' + C.chip(rel ? (rel.behind ? 'Diverged' : 'Local work ahead') : 'Remote not comparable') + '</div>'
          + C.properties([
            ['Branch', g.local.branch || 'unobserved'],
            ['Local commits', D.fmtInt(g.local.total) + ' · rolling scope'],
            ['Comparable refs', g.local.head && g.remote ? g.local.head + ' ↔ ' + g.remote.head : 'not established'],
            ['Ahead / behind', rel ? rel.ahead + ' / ' + rel.behind + ' · declared object-set difference' : 'unavailable'],
            ['Unpublished work', rel ? rel.ahead + ' · declared identity difference, never total subtraction' : 'unavailable'],
            ['Last local commit', g.local.last || 'unobserved'], ['Last observed remote commit', g.remote ? (g.remote.last || 'unobserved') : 'no safe remote'],
            ['Freshness', g.freshness], ['Observed at', D.formatInZone(g.observedAt, ctx.prefs.tz)],
          ]) + '</div>';
      }).join('') + '</div></section>'
      + '<section class="panel">' + C.head('Scope & provenance') + C.properties([
          ['Data mode', isDemo(ctx) ? 'DEMO / SYNTHETIC DATA' : 'REAL / OBSERVED'],
          ['Last observation', attached.map((p) => D.formatInZone(p.git.git.observedAt, ctx.prefs.tz)).join(' · ') || 'unobserved'],
          ['Repository scope', attached.map((p) => p.name).join(', ')],
          ['Counting rule', 'unique reachable commit objects · merges included'],
          ['Day assignment', 'committed-at date · UTC'],
          ['Range', rangeValid ? range.start + ' → ' + range.end : 'not established'],
          ['GitHub profile calendar', 'not collected · different metric'],
        ])
        + '<details class="git-provenance"><summary>Provenance</summary><div class="boundary-note"><h3>Rewritten history is a separate lineage</h3><p>Private and public sanitized histories are not comparable without an authorized verified mapping; none is included or inferred here.</p></div>'
        + '<p class="scope-note">Read-only projection. This UI never fetches, queries GitHub, changes refs or requests permissions.</p></details></section></div></div>';
  }

  /* --- coordination ------------------------------------------------------------------ */
  function coordination(ctx) {
    const p = ctx.project;
    const rr = p ? D.roleReadings(p) : { rolesAvailable: false, rolesReason: 'no project selected', byRole: null, workers: { availability: 'UNAVAILABLE', rows: [], counts: null } };
    const d = isDemo(ctx) ? demo() : null;
    const header = '<div class="page-stack">' + contextSelect(ctx, 'Coordination & Routing');
    if (isDemo(ctx)) {
      const agents = d.agents.filter((a) => a.project === p.id);
      return header + '<div class="workspace-links">' + C.route('project', 'button small', 'Project workspace ↗', { project: p.id }) + C.chip('ARCHITECTURAL DEMO · NOT IMPLEMENTED') + '</div>'
        + '<div class="grid ratio"><section class="panel">' + C.head('Hierarchical coordination', '<span class="meta">Optional strategy → operational delegation</span>')
        + '<div class="coord-tree">'
        + '<div class="coord-node optional"><span class="eyebrow">OPTIONAL STRATEGIC META-COORDINATOR</span><h3>Claude Opus</h3><span>Anthropic model · illustrative role only</span><small>Not instantiated · no inference · not counted in the 8 active agents</small></div>'
        + '<div class="coord-connector">Strategic brief ↓ illustrative future boundary</div>'
        + '<div class="coord-node"><span class="eyebrow">OPERATIONAL COORDINATOR / C0</span><h3>Codex coordinator</h3><span>OpenAI · demo/codex-coordinator · Codex CLI client</span><small>Decomposition → dispatch → independent integration review</small></div>'
        + '<div class="coord-connector">Frozen task briefs ↓ isolated worker routes</div>'
        + '<div class="coord-branches">' + agents.map((a) => {
          const v = global.MCFixture.providerById(a.provider);
          return '<div class="coord-node"><span class="eyebrow">' + esc(a.id) + ' / ' + esc(a.role === 'independent_reviewer' ? 'INDEPENDENT REVIEWER' : 'IMPLEMENTATION WORKER') + '</span><h3>' + esc(v.name) + '</h3><span>' + esc(a.task || 'unassigned') + '</span><small>' + esc(v.model || 'no model in use') + '</small></div>';
        }).join('') + '</div></div></section>'
        + '<section class="panel">' + C.head('Role & routing contract') + C.properties([
            ['Selected project', p.name], ['Mode', 'Delegated economy · illustrative future design'],
            ['Currently simulated', '1 operational coordinator + ' + agents.length + ' project agents'],
            ['Model vs provider', 'scenario alias vs inference vendor'], ['Client vs role', 'transport executable vs engineering responsibility'],
            ['Transport clients', [...new Set(agents.map((a) => global.MCFixture.providerById(a.provider).client))].join(' · ')],
            ['Routing evidence', 'synthetic task → worker assignment fixture'],
            ['Qualification', 'adaptive hierarchy NOT implemented or qualified'],
          ]) + '<div class="boundary-note"><h3>Strategy does not imply authority</h3><p>No approval, provider request or transition occurs in this UI. Later phases need separately qualified telemetry and governance.</p></div></section></div>'
        + '<section class="panel">' + C.head('Project scenario handoffs', '<span class="meta">synthetic evidence, not operational logs</span>')
        + (d.coordination.handoffs.filter((h) => h.project === p.id).map((h) => '<div class="handoff-row"><time>' + esc(h.time) + '</time><span><b>' + esc(h.from) + ' → ' + esc(h.to) + '</b><small>' + esc(h.event) + '</small></span>' + C.glyph('→') + '</div>').join('') || '<div class="scope-note">No handoffs declared for this project in the fixture.</div>') + '</section></div>';
    }
    return header
      + (rr.rolesAvailable || rr.rolesPartial
        ? '<section class="panel">' + C.head('Declared role assignments' + (rr.rolesPartial ? ' · partial' : ''), C.chip(rr.byRole ? rr.byRole.reduce((s, r) => s + r.assignments.length, 0) + ' assignments' : ''))
          + (rr.byRole ? rr.byRole.filter((r) => r.assignments.length).map((r) => '<h3>' + esc(r.role.replace(/_/g, ' ')) + ' · ' + (r.active != null ? r.active + ' active of ' + r.total : r.total + ' declared · active unobserved') + '</h3>'
            + '<div class="allocation">' + r.assignments.map((a) => '<span class="agent-chip">' + esc(a.id) + ' · ' + esc(a.provider || 'provider unobserved') + (a.model ? ' · ' + esc(a.model) : '') + (a.route ? ' · ' + esc(a.route) : '') + ' · ' + esc(D.ACTIVE_ASSIGNMENT_STATES.includes(a.state) ? 'active' : a.state) + '</span>').join('') + '</div>').join('') : '')
          + C.properties([['Mode', rr.mode || 'unobserved'], ['Observed at', rr.observedAt || 'unobserved'], ['Source freshness', rr.freshness || 'UNKNOWN' + ''], ['Active distribution', rr.activeKnown ? (rr.activeTotal == null ? '—' : rr.activeTotal) + ' assignment(s) with an observed active/running state' : 'unobserved — completed, paused, standby and unknown assignments are not current activity'], ['Role inference', 'never — roles are explicit assignments only']])
          + (rr.rolesPartial ? '<div class="scope-note">' + esc(rr.rolesReason) + '</div>' : '') + '</section>'
          + (rr.byRole && rr.byRole.some((r) => r.assignments.some((a) => a.task)) ? '<section class="panel">' + C.head('Task assignments') + C.properties(rr.byRole.flatMap((r) => r.assignments.filter((a) => a.task).map((a) => [a.id + ' → ' + a.task, r.role.replace(/_/g, ' ')]))) + '</section>' : '')
          + (p.coordination.coordination.handoffs.length ? '<section class="panel">' + C.head('Declared handoffs') + p.coordination.coordination.handoffs.map((h) => '<div class="handoff-row"><time>' + esc(h.at) + '</time><span><b>' + esc(h.from) + ' → ' + esc(h.to) + '</b><small>' + esc(h.event) + '</small></span>' + C.glyph('→') + '</div>').join('') + '</section>' : '')
        : C.unavailable('Coordination roles unobserved', rr.rolesReason, ctx.mode))
      + '<section class="panel">' + C.head('Roles vs workers vs work') + C.properties([
          ['Coordination roles', rr.rolesAvailable ? 'declared' : 'unobserved'],
          ['Declared worker rows', rr.workers.availability],
          ['Work counts', 'waits and actionable items — not agents and not roles'],
          ['Historical usage', 'never establishes a current role'],
          ['Orchestration', 'none — this page is a read-only projection'],
        ]) + '</section></div>';
  }

  /* --- settings ---------------------------------------------------------------------- */
  function settings(ctx) { return C.appearanceSettings(ctx); }

  global.MCPages = {
    PAGE_NAMES, NAV, overview, projects, project, execution, quality, activity, capacity,
    decisions, gitPage, coordination, settings, projectCard, allEvents, workSummary,
  };
})(typeof window !== 'undefined' ? window : globalThis);
