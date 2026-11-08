'use strict';
/* Mission Control — application controller.
 *
 * The ONLY writer of DOM in this UI. It owns:
 *   - the hash router (#page, #page/project) and the per-session view state (selected
 *     project, capability, task, git scope, search query);
 *   - ONE MCTelemetry controller (one fetch + one EventSource in REAL, the frozen local
 *     fixture in DEMO) whose transport badge is rendered independently of every source
 *     freshness verdict;
 *   - the allowlisted appearance/timezone preferences (localStorage failures are safe;
 *     MODE and authority are NEVER persisted — REAL is the default on every load);
 *   - the native <dialog> glass modal with Escape (native cancel), Tab focus wrapping and
 *     focus restoration to the exact opener.
 *
 * Live-update discipline: a snapshot whose REVISION did not change does not re-render the
 * page (the server mints revisions on content change only, so an age tick or an unchanged
 * frame leaves the DOM — focus, open dialogs, inputs, selections — exactly as it is). When a
 * real change arrives, only #page-content is replaced; the dialog lives outside it, the
 * open/closed state of its keyed <details> disclosures is restored for the SAME mode/page/
 * project scope, and the focused control is restored by its stable key. Nothing here
 * dispatches, approves or cancels work: every control is navigation or inspection.
 */
(function (global) {
  const D = global.MCDomain;
  const C = global.MCComponents;
  const P = global.MCPages;
  const T = global.MCTelemetry;
  const PREF_KEY = 'mc.appearance.v1';

  /* --- tiny DOM helpers -------------------------------------------------------------- */
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  function setHTML(el, html) { if (el) el.innerHTML = html; }

  /* --- application state -------------------------------------------------------------- */
  const state = { page: 'overview', project: null, cap: null, task: null, gitScope: 'all', query: '' };
  let prefs = D.validatePrefs(null);
  let mode = 'real';                 /* REAL is always the default; never persisted */
  let snapshot = null;
  let renderedRevision = null;
  let telemetry = null;
  let dialogOpener = null;
  let dialogOpenerKey = null;
  let ringFitFrame = null;

  /* --- preferences: allowlisted presentation values only ------------------------------ */
  let storageOk = true; /* a refused localStorage keeps the session working, just unpersisted */
  function loadPrefs() {
    let stored = null;
    try { stored = JSON.parse(global.localStorage.getItem(PREF_KEY) || 'null'); } catch (e) { stored = null; }
    prefs = D.validatePrefs(stored); /* unknown keys/values are dropped, never trusted */
    applyPrefs();
  }
  function savePrefs() {
    try {
      global.localStorage.setItem(PREF_KEY, JSON.stringify(prefs));
      storageOk = true;
    } catch (e) { storageOk = false; /* in-session values stay live; nothing else is touched */ }
  }
  function applyPrefs() {
    /* ROOT cause fix: the appearance styles key off html[data-tone=…]/html[data-type=…]/…,
       so the allowlisted values are written on the ROOT element. The body dataset carries
       the SAME allowlisted mirror (never anything else) so existing expectations about
       body attributes keep holding — both elements always agree because both are written
       from this one validated prefs object on every apply. */
    const root = document.documentElement;
    const b = document.body;
    const values = { tone: prefs.tone, type: prefs.type, density: prefs.density, spacing: prefs.spacing, graphs: prefs.graphs, motion: prefs.motion };
    for (const k of Object.keys(values)) { root.dataset[k] = values[k]; b.dataset[k] = values[k]; }
    root.dataset.rail = prefs.rail;
    /* The frozen collapse styles key off data-sidebar; mirror the SAME allowlisted rail value
       so the rail toggle actually collapses the labels the stylesheet already styles. */
    root.dataset.sidebar = prefs.rail;
    const toggle = $('#sidebar-toggle');
    if (toggle) {
      const collapsed = prefs.rail === 'collapsed';
      toggle.setAttribute('aria-expanded', String(!collapsed));
      toggle.setAttribute('aria-label', collapsed ? 'Expand sidebar' : 'Collapse sidebar');
    }
    updateAppearanceReadout();
  }

  /* --- resolved computed tokens: read back the CSS the browser actually applied ----------
   * Values come from getComputedStyle on the LIVE document (real elements first, root
   * computed values only as fallback) — never from hardcoded token tables, and never
   * from the stored preference strings themselves: the layout gap is the rowGap an ACTUAL
   * .page-stack/.grid resolves to (not #page-content, whose normal flex gap is not the
   * page rhythm), graph density is what the resolved CSS of an actual chart and the
   * secondary detail marker really did, and the sidebar width is the live shell's own
   * grid column. Everything is written through textContent on freshly created nodes, so
   * no value can become markup. */
  function readComputedTokens() {
    const out = [];
    const push = (label, value) => out.push([label, String(value == null || value === '' ? '—' : value)]);
    const bodyCS = getComputedStyle(document.body);
    const rootCS = getComputedStyle(document.documentElement);
    const fallbackVar = (name) => rootCS.getPropertyValue(name).trim();
    const panel = $('#page-content .panel') || $('.panel');
    const panelCS = panel ? getComputedStyle(panel) : null;
    const stack = $('#page-content .page-stack') || $('#page-content .grid');
    const stackCS = stack ? getComputedStyle(stack) : null;
    const secondaryText = $('#page-content .preview-secondary') || $('#page-content .secondary');
    const secondaryCS = secondaryText ? getComputedStyle(secondaryText) : null;
    const chart = $('#page-content .histogram');
    const chartCS = chart ? getComputedStyle(chart) : null;
    const detail = $('#page-content .secondary-chart');
    const detailCS = detail ? getComputedStyle(detail) : null;
    push('canvas', bodyCS.backgroundColor);
    push('surface', panelCS ? panelCS.backgroundColor : fallbackVar('--surface'));
    push('text', bodyCS.color);
    push('secondary text', secondaryCS ? secondaryCS.color : fallbackVar('--secondary'));
    push('scale', fallbackVar('--scale') || '1');
    push('body font size', bodyCS.fontSize);
    push('panel pad', panelCS ? panelCS.paddingTop : fallbackVar('--pad'));
    push('stack row gap', stackCS && stackCS.rowGap && stackCS.rowGap !== 'normal' ? stackCS.rowGap : fallbackVar('--gap'));
    push('radius', panelCS ? panelCS.borderTopLeftRadius : fallbackVar('--radius'));
    push('chart height', chartCS ? chartCS.height : '—');
    push('graph detail', detailCS ? (detailCS.display === 'none' ? 'hidden (resolved display:none)' : 'shown (resolved ' + detailCS.display + ')') : '—');
    const shell = $('.shell');
    let railWidth = fallbackVar('--rail');
    if (shell) {
      const col = getComputedStyle(shell).gridTemplateColumns.split(' ')[0];
      if (col) railWidth = col;
    }
    push('rail width', railWidth);
    push('motion', prefs.motion === 'system' ? 'system (OS decides)' : prefs.motion);
    push('tone', prefs.tone);
    push('timezone', prefs.tz === 'System' ? 'System → ' + D.systemTimeZone() : prefs.tz);
    return out;
  }
  function updateAppearanceReadout() {
    const grid = $('#token-grid');
    if (grid) {
      while (grid.firstChild) grid.removeChild(grid.firstChild); /* node removal, never markup parsing */
      for (const [label, value] of readComputedTokens()) {
        const cell = document.createElement('div');
        const name = document.createElement('span');
        name.textContent = label;
        const val = document.createElement('b');
        val.textContent = value;
        cell.appendChild(name); cell.appendChild(val);
        grid.appendChild(cell);
      }
    }
    const storage = $('#storage-state');
    if (storage) {
      storage.textContent = storageOk
        ? 'Preferences persist to localStorage under one allowlisted key.'
        : 'Storage is unavailable in this session — preferences stay in effect in-session only and are not persisted.';
      storage.setAttribute('data-storage', storageOk ? 'available' : 'unavailable');
    }
    const zone = $('#tz-resolved');
    if (zone) zone.textContent = 'System resolves to ' + D.systemTimeZone() + ' (host zone, read only at display time)';
  }

  /* --- routing ------------------------------------------------------------------------ */
  function parseHash() {
    const h = (global.location.hash || '#overview').replace(/^#/, '');
    const [rawPage, rawProject] = h.split('/');
    const page = rawPage && P.PAGE_NAMES[rawPage] ? rawPage : 'overview';
    state.page = page;
    state.project = rawProject || null;
    if (page === 'git') state.gitScope = 'all';
  }
  function go(hash) { if (('#' + hash.replace(/^#/, '')) === global.location.hash) render(); else global.location.hash = hash; }

  /* --- context for page renderers ------------------------------------------------------ */
  function context() {
    const projects = snapshot ? snapshot.projects : [];
    return {
      snapshot, mode, prefs, state,
      project: state.project ? (projects.find((p) => p.id === state.project) || projects[0] || null) : projects[0] || null,
    };
  }

  /* --- rendering ------------------------------------------------------------------------ */
  function navHTML() {
    /* Native anchors only: Tab/Enter stay the browser's own, focus stays visible. The visible
       .nav-label collapses with the rail, so each anchor also carries the same label as an
       escaped aria-label + title (the accessible name never disappears with the icon rail)
       and aria-current="page" marks the anchor whose destination IS the current page. */
    const parents = { project: 'projects', projectgit: 'git', coordination: 'execution' };
    const activePage = parents[state.page] || state.page;
    return P.NAV.map(([id, label]) =>
      '<a class="nav-item' + (activePage === id ? ' active' : '') + '" href="#' + id + '" data-page="' + id + '"'
      + ' aria-label="' + C.esc(label) + '" title="' + C.esc(label) + '"'
      + (activePage === id ? ' aria-current="page"' : '') + '>'
      + C.icon(id) + '<span class="nav-label">' + C.esc(label) + '</span></a>').join('');
  }
  function modeChrome() {
    const demo = mode === 'demo';
    $('#mode-select').value = demo ? 'demo' : 'real';
    $('#mode-caption').textContent = demo ? 'frozen local synthetic fixture · no connection' : 'live read-only pipeline';
    const banner = $('#mode-banner');
    banner.classList.toggle('demo', demo);
    setHTML(banner, demo
      ? '<span class="mode-symbol" aria-hidden="true">◇</span><b>DEMO / SYNTHETIC DATA</b><span>Immutable public-safe fixture. No real project, provider or repository is read, and no synthetic value ever enters the REAL pipeline.</span>'
      : '<span class="mode-symbol" aria-hidden="true">●</span><b>REAL / OBSERVED</b><span>Every reading comes from owning continuation records through the read-only live pipeline. Unobserved stays unobserved; nothing synthetic is substituted.</span>');
    $('#dialog-mode').textContent = demo ? 'DEMO / SYNTHETIC DATA' : 'REAL / OBSERVED';
    $('#footer-mode').textContent = demo ? 'DEMO / SYNTHETIC DATA · immutable fixture' : 'REAL / OBSERVED · live read-only';
  }
  /* --- live-revision presentation state (disclosures + focus) --------------------------
   * A genuine revision replaces #page-content markup. Two kinds of user state must survive
   * THAT replacement and nothing else: which <details> disclosures are open, and which
   * control held focus. Both are keyed by stable identity and scoped to the CURRENT
   * mode|page|project — a navigation, project or mode change starts from the native closed
   * state, so no open panel, focus key or stale DOM ever leaks across scopes. */
  function pageDetails() { return $$('#page-content details'); }
  function detailsKeyAt(list, i) {
    const d = list[i];
    if (d.id) return 'id:' + d.id;                       /* stable id wins (e.g. data-health) */
    const s = d.querySelector('summary');
    return 'ix:' + i + '|' + (s ? String(s.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 48) : '');
  }
  const disclosure = { scope: null, open: null };
  function rememberDisclosures(scope) {
    if (disclosure.scope !== scope) { disclosure.scope = scope; disclosure.open = Object.create(null); return; }
    const list = pageDetails();
    const open = Object.create(null);
    list.forEach((d, i) => { if (d.open) open[detailsKeyAt(list, i)] = true; });
    disclosure.open = open;                               /* wholesale recapture: nothing stale is retained */
  }
  function applyDisclosures() {
    if (!disclosure.open) return;
    const list = pageDetails();                           /* native details semantics stay authoritative */
    list.forEach((d, i) => { if (disclosure.open[detailsKeyAt(list, i)]) d.open = true; });
  }
  function focusedKey(el) {
    if (!el || !el.getAttribute || !el.tagName) return null;
    const tag = el.tagName;
    const a = (n) => el.getAttribute(n) || '';
    if (tag === 'SUMMARY') {                              /* summaries are focusable disclosure controls */
      const d = el.closest ? el.closest('details') : null;
      const list = pageDetails();                         /* dialog summaries own no page key: never touched */
      const i = d ? list.indexOf(d) : -1;
      return i >= 0 ? 'SUMMARY|' + detailsKeyAt(list, i) : null;
    }
    if (tag !== 'A' && tag !== 'BUTTON' && tag !== 'SELECT' && tag !== 'INPUT') return null; /* noninteractive body never owns a key */
    if (tag === 'A' && !el.hasAttribute('href')) return null;
    return tag + '|' + a('id') + '|' + a('href') + '|' + a('data-page') + '|' + a('data-action') + '|'
      + a('data-pref') + '|' + a('data-cap') + '|' + a('data-task') + '|' + a('data-worker') + '|'
      + a('data-project') + '|' + a('data-provider') + '|' + a('data-decision') + '|'
      + a('data-heatmap-day') + '|' + a('aria-label');
  }
  function restoreFocus(key) {
    if (!key) return;
    const nav = $('#navigation'), content = $('#page-content');
    const replaced = (x) => (nav && nav.contains(x)) || (content && content.contains(x));
    /* Only controls inside the regions this render replaced are candidates — an unaffected
     * modal, toolbar or header control can never be stolen or refocused from here. */
    const el = $$('a[href],button,select,input,summary').find((x) => replaced(x) && focusedKey(x) === key);
    if (el) { try { el.focus(); } catch (e) { /* focus is best-effort */ } }
  }
  function render() {
    const scope = mode + '|' + state.page + '|' + (state.project || '');
    const before = document.activeElement;
    const key = focusedKey(before);
    rememberDisclosures(scope);                            /* capture open details before replacement */
    setHTML($('#navigation'), navHTML());
    $('#page-title').textContent = P.PAGE_NAMES[state.page] || 'Mission Control';
    /* The pages registry exports gitPage(ctx, projectLocal) — there is no P.git/P.projectgit
       property, so the generic lookup silently fell back to the overview. Route the two git
       destinations explicitly; every other page keeps the registry + overview fallback, and
       gitPage itself still owns the genuine unavailable states (no fetch, no fake readings). */
    const ctx = context();
    const fn = state.page === 'git' ? () => P.gitPage(ctx, false)
      : state.page === 'projectgit' ? () => P.gitPage(ctx, true)
      : (P[state.page] || P.overview);
    let html;
    try { html = fn(ctx); } catch (e) {
      html = '<section class="panel"><div class="empty-state"><h3>This view could not be rendered.</h3><p class="small secondary">'
        + C.esc(String(e && e.message || e)) + '</p></div><div class="scope-note">The last valid snapshot is retained; a view error never substitutes synthetic data.</div></section>';
    }
    setHTML($('#page-content'), html);
    applyDisclosures();                                    /* reopen the disclosures this scope had open */
    renderedRevision = snapshot ? snapshot.revision : null;
    if (key && document.activeElement !== before) restoreFocus(key);
    modeChrome();
    updateAppearanceReadout(); /* the token grid shows the values THIS render actually applied */
    C.fitRingLabels(document);
  }

  /* --- transport badge (independent of every source freshness) --------------------------- */
  function transportBadge(tState, label, detail) {
    setHTML($('#conn-slot'), C.connPill(tState, label, detail));
    const side = $('#sidebar-transport');
    if (side) side.textContent = label + (mode === 'demo' ? ' · synthetic' : '');
  }

  /* --- dialog ---------------------------------------------------------------------------- */
  function focusables() {
    return $$('#dialog button, #dialog a[href], #dialog select, #dialog input, #dialog [tabindex]:not([tabindex="-1"])')
      .filter((el) => !el.disabled && el.offsetParent !== null);
  }
  function openDialog(title, bodyHTML, scopeNote) {
    const dlg = $('#dialog');
    if (!dlg || typeof dlg.showModal !== 'function') return;
    dialogOpener = document.activeElement;
    dialogOpenerKey = focusedKey(dialogOpener);            /* a live revision may replace the opener node */
    $('#dialog-title').textContent = title;
    setHTML($('#dialog-body'), bodyHTML);
    C.fitRingLabels($('#dialog-body'));
    $('#dialog-scope').textContent = scopeNote || 'Read-only inspection · no operational actions exist in this UI';
    $('#dialog-mode').textContent = mode === 'demo' ? 'DEMO / SYNTHETIC DATA' : 'REAL / OBSERVED';
    if (!dlg.open) dlg.showModal();
    const first = focusables()[0];
    if (first) first.focus(); else $('#dialog-title').focus();
  }
  function closeDialog() {
    const dlg = $('#dialog');
    if (dlg && dlg.open) dlg.close();
  }

  /* --- telemetry wiring ------------------------------------------------------------------- */
  function startTelemetry() {
    telemetry = T.create({
      mode: 'real',
      onSnapshot(s) {
        if (s == null) { snapshot = null; renderedRevision = null; render(); return; } /* mode switch cleared the old mode's data at once */
        const changed = !snapshot || s.revision !== snapshot.revision;
        const structureChanged = !snapshot || s.projects.length !== snapshot.projects.length
          || s.projects.some((p, i) => !snapshot.projects[i] || p.id !== snapshot.projects[i].id);
        snapshot = s;
        if (changed || structureChanged || s.revision !== renderedRevision) render();
      },
      onTransport: transportBadge,
      onQuality(note) {
        const slot = $('#quality-slot');
        setHTML(slot, note ? '<div class="quality-note" role="status">' + C.esc(note) + '</div>' : '');
      },
    });
    telemetry.start();
  }

  /* --- event delegation --------------------------------------------------------------------- */
  function projectIds() { return snapshot ? snapshot.projects.map((p) => p.id) : []; }
  function wireEvents() {
    global.addEventListener('hashchange', () => { parseHash(); render(); });
    global.addEventListener('resize', () => {
      if (ringFitFrame !== null) return;
      ringFitFrame = global.requestAnimationFrame(() => {
        ringFitFrame = null;
        C.fitRingLabels(document);
      });
    });

    document.addEventListener('click', (ev) => {
      /* A native disclosure nested inside a routed panel (the REAL decision hero's
         collapsed blocker text) keeps its OWN default action: toggling the summary must
         never also navigate the enclosing panel link. Anything carrying a data-action
         still falls through to the switch below. */
      const disclosure = ev.target.closest ? ev.target.closest('details') : null;
      if (disclosure && !(ev.target.closest && ev.target.closest('[data-action]'))) return;
      const link = ev.target.closest ? ev.target.closest('a[data-page]') : null;
      if (link) { go(link.getAttribute('href').slice(1)); return; }
      const btn = ev.target.closest ? ev.target.closest('[data-action]') : null;
      if (!btn) return;
      const action = btn.getAttribute('data-action');
      switch (action) {
        case 'select-cap': state.cap = btn.getAttribute('data-cap'); state.task = null; render(); break;
        case 'select-task': state.task = btn.getAttribute('data-task'); render(); break;
        case 'select-project': break; /* handled by change */
        case 'project-search': break;
        case 'task-dialog': {
          const wid = btn.getAttribute('data-worker');
          const ctx = context();
          const row = ctx.project ? ctx.project.workers.rows.find((r) => r.id === wid) : null;
          if (row) openDialog('Worker row — ' + row.id,
            '<div class="property-grid">' + [
              ['Declared label', row.label || 'none'], ['State', row.state + ' · ' + row.freshness],
              ['Age', row.ageSeconds != null ? row.ageSeconds + 's' : 'unknown'],
              ['Model requested', row.modelRequested || 'unobserved'], ['Model observed', row.modelObserved || 'unobserved — a request is never an observation'],
              ['Provider requested', row.providerRequested || 'unobserved'], ['Provider observed', row.providerObserved || 'unobserved'],
              ['Role', 'never inferred from a worker row'],
            ].map(([a, b]) => '<div><span>' + C.esc(a) + '</span><b>' + C.esc(b) + '</b></div>').join('') + '</div>'
            + '<div class="scope-note">A declared worker row is the coordinator\'s own declaration, aged per row; it is not a role, not an agent identity and not current activity by itself.</div>');
          break;
        }
        case 'decision-dialog': {
          const pid = btn.getAttribute('data-project');
          const ctx = context();
          const p = (snapshot ? snapshot.projects : []).find((x) => x.id === pid) || ctx.project;
          if (!p) break;
          openDialog('Declared human gate — ' + p.name,
            (p.blockers.length ? p.blockers.map((b) => '<div class="health-item"><b>' + C.esc(b.kind || 'blocker') + '</b><div>' + C.esc(b.detail) + '</div></div>').join('') : '<p class="small secondary">No structured blocker row; the state reason is: ' + C.esc(p.stateReason || 'unavailable') + '</p>')
            + '<div class="scope-note">Inspection only: no approve, dispatch or cancel control exists in this UI. Gates are resolved in the record\'s own governance.</div>');
          break;
        }
        case 'health': {
          const health = D.dataHealth(snapshot);
          openDialog('Data health & mode',
            /* Same reusable component as the page disclosure, but under the dialog's own
               fixed id: the modal stays in the DOM after close, so reusing "data-health"
               here would leave two elements owning one id in one document. */
            C.healthSection(health, 'dialog-data-health')
            + '<div class="property-grid"><div><span>Mode</span><b>' + (mode === 'demo' ? 'DEMO / SYNTHETIC' : 'REAL / OBSERVED') + '</b></div>'
            + '<div><span>Transport</span><b>' + C.esc($('#conn-slot').textContent.trim() || 'starting') + '</b></div>'
            + '<div><span>Snapshot observed</span><b>' + C.esc(snapshot ? D.formatInZone(snapshot.observedAt, prefs.tz) : '—') + '</b></div>'
            + '<div><span>Population</span><b>' + (snapshot ? (snapshot.populationComplete ? 'complete (' + snapshot.projects.length + ' rows)' : 'PARTIAL — ' + (snapshot.droppedProjects || 0) + ' unreadable row(s)') : '—') + '</b></div></div>'
            + '<div class="scope-note">Transport state is a connection verdict only. Each source carries its own freshness; a known zero stays zero and an unknown is never drawn as one.</div>');
          break;
        }
        case 'reset-prefs': prefs = D.validatePrefs(null); savePrefs(); applyPrefs(); render(); break;
        case 'close-dialog': closeDialog(); break;
        default: break;
      }
    });

    document.addEventListener('change', (ev) => {
      const el = ev.target;
      if (!el || !el.getAttribute) return;
      const action = el.getAttribute('data-action');
      if (action === 'select-project') {
        state.project = el.value; state.cap = null; state.task = null;
        go(state.page + '/' + state.project);
      } else if (action === 'git-scope') {
        state.gitScope = el.value === 'all' ? 'all' : el.value; render();
      } else if (action === 'pref') {
        const key = el.getAttribute('data-pref');
        if (D.PREF_KEYS[key] && D.PREF_KEYS[key].includes(el.value)) { prefs[key] = el.value; savePrefs(); applyPrefs(); render(); }
      } else if (el.id === 'mode-select') {
        const next = el.value === 'demo' ? 'demo' : 'real';
        if (next !== mode) { mode = next; telemetry.setMode(next); modeChrome(); } /* mode is NEVER persisted */
      }
    });

    document.addEventListener('input', (ev) => {
      const el = ev.target;
      if (el && el.getAttribute && el.getAttribute('data-action') === 'project-search') {
        state.query = el.value;   /* filter live, keep focus: patch rows without a full re-render */
        render();
        const again = $('input[data-action="project-search"]');
        if (again) { again.focus(); try { again.setSelectionRange(again.value.length, again.value.length); } catch (e) { /* type=search may refuse */ } }
      }
    });

    /* Day cells: focus shows the exact count; arrows walk the grid (roving tabindex). */
    function readDay(el) {
      if (el && el.classList && el.classList.contains('heat') && el.hasAttribute('data-heatmap-day')) {
        const panel = el.closest('.heatmap-panel');
        const reading = panel ? panel.querySelector('.day-reading') : null;
        if (reading) reading.textContent = el.getAttribute('data-heatmap-day') + ': ' + el.getAttribute('data-count') + ' commits (observed window)';
      }
    }
    document.addEventListener('focusin', (ev) => {
      readDay(ev.target);
      const nav = $('#navigation');
      if (!nav || !nav.contains(ev.target) || !ev.target.closest('.nav-item')) return;
      const linkBox = ev.target.getBoundingClientRect(), navBox = nav.getBoundingClientRect();
      if (linkBox.right > navBox.right) nav.scrollLeft += linkBox.right - navBox.right + 4;
      else if (linkBox.left < navBox.left) nav.scrollLeft -= navBox.left - linkBox.left + 4;
    });
    document.addEventListener('keydown', (ev) => {
      const dlg = $('#dialog');
      if (dlg && dlg.open && ev.key === 'Tab') {        /* wrap Tab inside the open dialog */
        const items = focusables();
        if (!items.length) return;
        const first = items[0], last = items[items.length - 1];
        if (ev.shiftKey && document.activeElement === first) { ev.preventDefault(); last.focus(); }
        else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); }
        return;
      }
      const cell = ev.target;
      if (cell && cell.classList && cell.classList.contains('heat') && cell.hasAttribute('data-heatmap-day')
        && ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(ev.key)) {
        ev.preventDefault();
        const cells = $$('.heatmap-grid button.heat[data-heatmap-day]');
        const i = cells.indexOf(cell);
        const step = ev.key === 'ArrowLeft' ? -1 : ev.key === 'ArrowRight' ? 1 : ev.key === 'ArrowUp' ? -7 : 7;
        const next = cells[i + step];
        if (next) { cells.forEach((c) => c.setAttribute('tabindex', '-1')); next.setAttribute('tabindex', '0'); next.focus(); }
      }
    });

    const dlg = $('#dialog');
    if (dlg) {
      dlg.addEventListener('close', () => {           /* restore focus to the exact opener */
        if (dialogOpener && document.contains(dialogOpener)) { try { dialogOpener.focus(); } catch (e) { /* gone */ } }
        else if (dialogOpenerKey) restoreFocus(dialogOpenerKey); /* the opener node was replaced by a re-render */
        dialogOpener = null; dialogOpenerKey = null;
      });
      dlg.addEventListener('cancel', (ev) => { ev.preventDefault(); closeDialog(); }); /* Escape closes cleanly */
    }
    const toggle = $('#sidebar-toggle');
    if (toggle) toggle.addEventListener('click', () => {
      prefs.rail = prefs.rail === 'collapsed' ? 'expanded' : 'collapsed'; /* IDE-style rail toggle, persisted as appearance only */
      savePrefs(); applyPrefs();
    });
  }

  /* --- boot ---------------------------------------------------------------------------------- */
  function boot() {
    loadPrefs();
    parseHash();
    wireEvents();
    startTelemetry();
    render();
    global.addEventListener('beforeunload', () => { if (telemetry) telemetry.dispose(); });
  }

  global.MCApp = {
    boot, render, state, navHTML,
    get mode() { return mode; },
    get snapshot() { return snapshot; },
    get prefs() { return prefs; },
    telemetry: () => telemetry,
    openDialog, closeDialog, transportBadge,
    updateAppearanceReadout, readComputedTokens,
  };

  if (typeof document === 'undefined') {
    /* Headless (Node oracles): the controller is exposed but never started — no DOM,
       no fetch, no stream. Browser boot happens on DOMContentLoaded below. */
  } else if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})(typeof window !== 'undefined' ? window : globalThis);
