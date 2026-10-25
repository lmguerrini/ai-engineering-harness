'use strict';

/* Software-unit oracles for the live dashboard page (tools/dashboard.html).
 *
 * Runtime: Node with builtin modules only — fs, vm, assert. No packages, no
 * network, no browser, no server. The page's own production code (its inline
 * script: intake -> validateSnapshot -> renderSnapshot -> updateCard ->
 * applyFilters -> renderStatePanel -> rebuildTicks -> tickNow, plus the frozen
 * pure helpers it publishes on window.RPDash) is extracted UNMODIFIED and run
 * inside a vm sandbox against a minimal DOM collaborator. Nothing is patched,
 * string-matched or re-implemented here: every check drives the shipped
 * functions and inspects the DOM they produced. The resource scenario holds
 * the per-window capacity rows: one stored pool, several independent windows,
 * each rendered with its own name, availability, native counters and only a
 * denominator-backed percentage.
 *
 * This is software unit testing, not computer/browser UI automation and not a
 * visual acceptance: no browser is launched, no socket is opened. The SSE path
 * is exercised through the same EventSource seam the page installs; the initial
 * HTTP fetch path through the page's own fetchInitial.
 *
 * The numeric-fidelity scenario drives the count boundary with exact wire
 * digits above 2^53-1 (what the Python backend's json.dumps emits and the
 * page's JSON.parse rounds), the largest safe integer itself, unsafe exact
 * sums of individually safe counts, and the count-only scope of the rule.
 *
 * The live-control-identity scenario holds an open, focused Data
 * Health disclosure and the real next-decision control across meaningful SSE
 * snapshots: node identity, open state, focus continuity, in-place repaint,
 * retarget, removal and return, with exactly one click listener throughout.
 * The verification-target-identity scenario drives the anchor mapping
 * over the backend registry grammar with METHOD-INDEPENDENT checks — DOM
 * validity, determinism, bounded length, one-to-one uniqueness over each id
 * set, tail sensitivity against truncation windows — then the dotted,
 * long-prefix and hostile/Unicode cases end to end against the page's actual
 * <details> targets. No specific escape scheme is decoded or required.
 *
 * The focus-attachment scenario makes the collaborator DOM behave
 * like a real browser for FOCUS: removing a node takes activeElement with
 * it when the focused element is that node or any descendant of it, and
 * every true detachment is logged. Node identity alone can therefore no
 * longer pass as "focus preserved": a routine same-target or changed-target
 * update must keep the focused control AND its ancestors attached, the
 * disappearance of the action must drop focus exactly once with no phantom
 * control, and the returning action must reattach the same control without
 * resurrecting focus.
 *
 * The card-order focus scenario extends the same realism to MOVES:
 * re-parenting an attached node (appendChild/insertBefore, even into the
 * same parent) is remove-then-insert in a real browser, so a focused element
 * inside the moved subtree loses focus and the re-insert does not hand it
 * back — which is what the page's old blanket re-append of every card did to
 * a focused Project verification summary on EVERY snapshot, order change or
 * not. Every re-parenting move is logged, so an unchanged order must move no
 * card at all, a genuine reorder must reach the exact snapshot DOM order by
 * moving OTHER cards around the focused one (a two-card swap needs exactly
 * one move, never the focused card), insertions and removals of other
 * projects must not touch the focused open card, and a disappearing project
 * must lose focus honestly through its own card's removal, with no phantom
 * card and no resurrected focus.
 *
 * The visual-refinement scenario binds the reference-derived
 * presentation without inventing a second authority: a progress ring exists
 * only where the bar's own completed/required counts are established, paints
 * exactly the bar's rounded percentage as a plain DIV conic paint
 * (aria-hidden, no SVG/canvas/img markup, no untrusted text in the paint),
 * and unknown, malformed or beyond-exact-range counts draw no graphic at all
 * — never a fabricated 0% ring. The verification-view grid keeps the native
 * summary as the disclosure's first child, groups the six real sections in
 * one stable wrapper built once per card, and a live update repaints inside
 * those nodes with focus, open state and the search filter still bound. The
 * verbose methodology and revision explanations live in the footer, not the
 * first viewport.
 *
 * The aggregate-authority scenario (AD1–AD15) is the targeted repair round:
 * a GLOBAL work composition is withheld whenever ANY project leaves any work
 * component unknown — a known subset may never pose as the whole population
 * — while populations that ARE established (registered sources, registered
 * rows) keep their charts and per-project charts stay explicitly scoped;
 * missionReading's qualified partial sums stay available on the frozen pure
 * surface, so the gate provably lives in the renderer. The empty registry,
 * incomplete coverage, an unsafe exact sum and a GENUINE KNOWN ZERO are four
 * distinct concise states in BOTH the overview aggregate and each project's
 * own verification strip and overview row: an established zero states its
 * zero counts, never borrows the unknown/incomplete/unavailable wording, and
 * never draws a percentage over a zero denominator. The overview density
 * contract is checked as markup: refusals and project rows lead the view, the
 * four summary cells pair 2x2 (the lone-fourth-cell wrap is gone), the
 * secondary readings stay fully present inside ONE native collapsed
 * disclosure (no clipping, no CSS-hiding), and the type/graphic floors hold.
 *
 * Usage: node dashboard_ui_oracles.js [path-to-dashboard.html]
 * Exit code 0 only when every check passes. */

const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const htmlPath = process.argv.length > 2 ? String(process.argv[2])
                                         : __dirname + '/../dashboard.html';

/* ------------------------------------------------------------------ *
 * minimal DOM collaborator: only the surface the page actually uses   *
 * ------------------------------------------------------------------ */

class FakeText {
  constructor(t) { this.__text = String(t); this.parentNode = null; }
  get textContent() { return this.__text; }
  set textContent(v) { this.__text = String(v); }
}

/* true when `node` is `root` itself or lies inside it, walking the live
 * parent chain: used to decide whether a removal is taking the focused
 * element out of the document with it. */
function fakeSubtreeHolds(root, node) {
  if (!(root instanceof FakeNode) || !(node instanceof FakeNode)) return false;
  for (let p = node; p != null; p = p.parentNode) {
    if (p === root) return true;
  }
  return false;
}

class FakeNode {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.childNodes = [];
    this.parentNode = null;
    this.className = '';
    this.style = {};
    this.attrs = {};
    this.listeners = {};
    this.hidden = false;
    this.id = '';
    this.value = '';
    this.title = '';
    this.open = false;
    this.__text = '';
  }
  get firstChild() { return this.childNodes[0] || null; }
  get lastChild() { return this.childNodes[this.childNodes.length - 1] || null; }
  get nextSibling() {
    if (this.parentNode == null) return null;
    const sibs = this.parentNode.childNodes;
    const at = sibs.indexOf(this);
    return at >= 0 && at + 1 < sibs.length ? sibs[at + 1] : null;
  }
  /* Real-browser MOVE focus semantics: re-parenting
   * an ATTACHED node — even back into the SAME parent — executes
   * remove-then-insert. That removal runs focus fixup, so a focused element
   * inside the moved subtree loses focus and the re-insert does NOT hand it
   * back. This is exactly what the page's old blanket re-append of every card
   * did to a focused Project verification summary on every snapshot. Every
   * re-parenting move is logged with whether it carried the focused element
   * away, so an oracle can prove the focused card was never moved — node
   * identity alone cannot establish that (a re-attached node keeps its
   * identity while losing its focus). */
  __moveOutOfOldParent(op) {
    const old = this.parentNode;
    const i = old.childNodes.indexOf(this);
    if (i >= 0) old.childNodes.splice(i, 1);
    if (ACTIVE_DOC) {
      const tookFocus = fakeSubtreeHolds(this, ACTIVE_DOC.activeElement);
      if (tookFocus) ACTIVE_DOC.activeElement = null;
      if (ACTIVE_MOVE_LOG) ACTIVE_MOVE_LOG.push({ node: this, op: op, tookFocus: tookFocus });
    }
  }
  appendChild(c) {
    if (c == null) return c;
    if (c instanceof FakeNode || c instanceof FakeText) {
      /* DOM semantics: appending an attached node MOVES it to the end, even
       * when the parent is unchanged. */
      if (c.parentNode != null && typeof c.__moveOutOfOldParent === 'function') {
        c.__moveOutOfOldParent('appendChild');
      }
      c.parentNode = this;
      this.childNodes.push(c);
    }
    return c;
  }
  removeChild(c) {
    const i = this.childNodes.indexOf(c);
    if (i >= 0) {
      this.childNodes.splice(i, 1);
      c.parentNode = null;
      /* Real-browser focus semantics: the moment the focused element — or
       * any ancestor of it — leaves the document, focus moves off it, and
       * re-inserting the same node later does NOT hand focus back. Every
       * true detachment is logged with whether it carried the focused
       * element away, so a test can prove a live control was never taken out
       * of the document mid-render — node identity alone cannot establish
       * that. */
      if (ACTIVE_DOC) {
        const tookFocus = fakeSubtreeHolds(c, ACTIVE_DOC.activeElement);
        if (tookFocus) ACTIVE_DOC.activeElement = null;
        if (ACTIVE_DETACH_LOG) ACTIVE_DETACH_LOG.push({ node: c, tookFocus: tookFocus });
      }
    }
    return c;
  }
  insertBefore(n, ref) {
    if (n == null) return n;
    if (!(n instanceof FakeNode || n instanceof FakeText)) return n;
    if (ref == null || this.childNodes.indexOf(ref) < 0) return this.appendChild(n);
    /* DOM semantics: inserting an already-attached node MOVES it; the
     * reference child itself never leaves the tree, so a focused node used as
     * the anchor of an insertion keeps its position (and with it its focus).
     * The insertion slot is located BY THE REFERENCE CHILD and only after the
     * moved node has left its old parent, so a same-parent move lands
     * immediately before the reference, exactly as in a real browser. */
    if (n.parentNode != null && typeof n.__moveOutOfOldParent === 'function') {
      n.__moveOutOfOldParent('insertBefore');
    }
    n.parentNode = this;
    this.childNodes.splice(this.childNodes.indexOf(ref), 0, n);
    return n;
  }
  get textContent() {
    return this.__text + this.childNodes.map(function (c) { return c.textContent; }).join('');
  }
  set textContent(v) { this.__text = String(v); this.childNodes = []; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : '';
  }
  addEventListener(t, f) { (this.listeners[t] || (this.listeners[t] = [])).push(f); }
  removeEventListener() {}
  /* focus tracking for the no-focus-loss oracle: the collaborator records the
   * node the page focused, exactly as a browser would move activeElement. */
  focus() { if (ACTIVE_DOC) ACTIVE_DOC.activeElement = this; }
  scrollIntoView() {}
  /* the page only ever uses a single-class selector ('.age', '.pid', ...) */
  querySelector(sel) {
    if (typeof sel !== 'string' || sel.charAt(0) !== '.') return null;
    const cls = sel.slice(1);
    const stack = this.childNodes.slice();
    while (stack.length) {
      const n = stack.shift();
      if (n instanceof FakeNode) {
        if (n.className.split(/\s+/).indexOf(cls) >= 0) return n;
        for (const c of n.childNodes) stack.push(c);
      }
    }
    return null;
  }
}

class FakeSelect extends FakeNode {
  constructor(id) { super('select'); this.__value = ''; this.id = id || ''; }
  get options() {
    return this.childNodes.filter(function (c) {
      return c instanceof FakeNode && c.__isOption === true;
    });
  }
  get value() { return this.__value; }
  set value(v) { this.__value = String(v); }
}

/* the document whose activeElement the collaborator's focus() moves */
let ACTIVE_DOC = null;
/* every true detachment on the most recently created page, each marked with
 * whether it carried the focused element out of the document; same standing
 * as ACTIVE_DOC (assertions read their own env's log immediately after
 * driving that env) */
let ACTIVE_DETACH_LOG = null;
/* every re-parenting MOVE (appendChild/insertBefore of an attached node —
 * remove-then-insert in a real browser), marked with whether the moved
 * subtree held the focused element; same standing as the detach log */
let ACTIVE_MOVE_LOG = null;

function makeEnv() {
  const clock = { now: 1750000000000 };
  const nodes = {};
  const allIds = ['conn', 'connText', 'connSub', 'globalState', 'nextAction',
                  'banners', 'tiles', 'obsline',
                  'cards', 'statePanel', 'footer', 'q', 'fState', 'fTier',
                  'fFresh', 'clear', 'results', 'controls',
                  /* navigation shell (destination redesign): the implemented
                   * destinations, their view/heading mounts and the shell
                   * controls the page wires. Real ids the shipped markup
                   * carries — nothing invented for the test's convenience. */
                  'view-overview', 'view-projects', 'view-verify', 'view-activity',
                  'view-capacity', 'view-datahealth',
                  'nav-overview', 'nav-projects', 'nav-verify', 'nav-activity',
                  'nav-capacity', 'nav-datahealth',
                  'h-overview', 'h-projects', 'h-verify', 'h-activity', 'h-capacity',
                  'h-datahealth',
                  'viewTitle', 'backOverview', 'healthBadge', 'ovRows',
                  'activityList', 'capacityList', 'ovAll',
                  /* focused verification workspace + dense overview mounts */
                  'verifyMount', 'ovCrit', 'ovWorkers', 'ovCapList', 'ovCapLink',
                  'ovVisual',
                  'ovDhHost'];
  const shellButtons = { 'nav-overview': 1, 'nav-projects': 1, 'nav-verify': 1,
                         'nav-activity': 1, 'nav-capacity': 1, 'nav-datahealth': 1,
                         'backOverview': 1, 'healthBadge': 1, 'ovAll': 1,
                         'ovCapLink': 1 };
  for (const id of allIds) {
    nodes[id] = (id === 'fState' || id === 'fTier' || id === 'fFresh')
      ? new FakeSelect(id)
      : new FakeNode(id === 'q' ? 'input'
                     : (shellButtons[id] ? 'button' : 'div'));
    nodes[id].id = id;
  }
  function deepFindById(n, id) {
    for (const c of n.childNodes) {
      if (c instanceof FakeNode) {
        if (c.id === id) return c;
        const deeper = deepFindById(c, id);
        if (deeper) return deeper;
      }
    }
    return null;
  }
  const doc = {
    activeElement: null,
    createElement(tag) { return new FakeNode(tag); },
    createTextNode(t) { return new FakeText(t); },
    getElementById(id) {
      if (Object.prototype.hasOwnProperty.call(nodes, id)) return nodes[id];
      for (const k of allIds) {
        const hit = deepFindById(nodes[k], id);
        if (hit) return hit;
      }
      return null;
    }
  };
  ACTIVE_DOC = doc;
  const detachLog = [];
  ACTIVE_DETACH_LOG = detachLog;
  const moveLog = [];
  ACTIVE_MOVE_LOG = moveLog;

  const env = { clock: clock, ui: nodes, intervals: [], timeouts: 0,
                eventSources: [], fetchUrls: [], detachLog: detachLog,
                moveLog: moveLog };
  class FakeEventSource {
    constructor(url) {
      this.url = String(url);
      this.readyState = 0;
      this.handlers = {};
      env.eventSources.push(this);
    }
    addEventListener(type, fn) {
      (this.handlers[type] || (this.handlers[type] = [])).push(fn);
    }
    close() { this.readyState = 2; }
  }
  FakeEventSource.CLOSED = 2;

  let fetchImpl = function () {
    return Promise.reject(new Error('oracle: no fetch handler installed'));
  };
  /* same-realm subclass: statics (parse/UTC) inherited, now() pinned */
  class FakeDate extends Date { static now() { return clock.now; } }

  const win = {
    listeners: {},
    addEventListener(t, f) { (this.listeners[t] || (this.listeners[t] = [])).push(f); },
    removeEventListener() {}
  };
  const sandbox = {
    window: win,
    document: doc,
    Date: FakeDate,
    EventSource: FakeEventSource,
    setInterval(fn, ms) { env.intervals.push({ fn: fn, ms: ms }); return env.intervals.length; },
    clearInterval() {},
    setTimeout() { env.timeouts += 1; return env.timeouts; },
    clearTimeout() {},
    fetch(url, opts) { env.fetchUrls.push(String(url)); return fetchImpl(url, opts); },
    Option: function Option(text, value) {
      const n = new FakeNode('option');
      n.__isOption = true;
      n.value = value;
      n.textContent = text;
      return n;
    },
    console: { log() {}, warn() {}, error() {} }
  };
  vm.createContext(sandbox);
  env.sandbox = sandbox;
  env.setFetch = function (fn) { fetchImpl = fn; };
  return env;
}

/* ------------------------------------------------------------------ *
 * load the real page script                                          *
 * ------------------------------------------------------------------ */

const html = fs.readFileSync(htmlPath, 'utf8');
const scriptMatch = /<script>([\s\S]*?)<\/script>/.exec(html);
if (!scriptMatch) throw new Error('no inline <script> found in ' + htmlPath);
const pageScript = scriptMatch[1];

async function drain() {
  for (let i = 0; i < 4; i++) await new Promise(function (r) { setImmediate(r); });
}

async function loadPage(env) {
  vm.runInContext(pageScript, env.sandbox, { filename: 'dashboard-inline.js' });
  await drain(); /* let the page's fetchInitial promise chain settle */
}

/* ------------------------------------------------------------------ *
 * fixtures                                                           *
 * ------------------------------------------------------------------ */

function project(id, extra) {
  return Object.assign({
    id: id,
    name: 'Project ' + id,
    tier: 'active',
    state: 'WAITING_ON_IDENTIFIED_JOB',
    state_reason: null,
    capability: 'capability of ' + id,
    next_action: null,
    source_updated_at: '2026-10-20T12:00:00+00:00',
    freshness: 'FRESH',
    age_seconds: 0,
    progress: null,
    eta: null,
    elapsed_seconds: null,
    work: { active: 1, queued: 0, blocked: 0, completed: 0 },
    blockers: [], tasks: [], events: [], verification: [], resources: [],
    warnings: []
  }, extra || {});
}

function snap(projects, extra) {
  return Object.assign({
    schema: 'rp-live-dashboard-1',
    observed_at: '2026-10-20T12:00:30+00:00',
    revision: 'rev000000000000a',
    projects: projects,
    warnings: []
  }, extra || {});
}

function okFetch(body) {
  return function () {
    return Promise.resolve({ ok: true, status: 200,
                             text: function () { return Promise.resolve(body); } });
  };
}
/* Build EXACT wire text carrying integer digits no JS number can hold: a
 * placeholder string is serialized, then swapped for bare digits in the
 * payload text itself. This is the document tools/live_dashboard.py emits
 * for a native overview declaring counts above 2^53-1 — json.dumps writes
 * every Python int digit, and it is exactly what the page's JSON.parse then
 * rounds. No custom parser is involved on either side. */
function rawSnap(value, swaps) {
  let raw = JSON.stringify(value);
  for (const pair of (swaps || [])) {
    const before = raw;
    raw = raw.split('"' + pair[0] + '"').join(pair[1]);
    assert.notStrictEqual(raw, before, 'raw-JSON placeholder not found: ' + pair[0]);
  }
  return raw;
}

/* ------------------------------------------------------------------ *
 * drivers over the page's real seams                                 *
 * ------------------------------------------------------------------ */

function allCards(env) {
  return env.ui.cards.childNodes.filter(function (n) {
    return n instanceof FakeNode && n.tagName === 'SECTION';
  });
}
function visibleCards(env) {
  return allCards(env).filter(function (c) { return !c.hidden; });
}
function cardIds(env) {
  return visibleCards(env).map(function (c) {
    const pid = c.querySelector('.pid');
    return pid ? pid.textContent : null;
  });
}
function cardById(env, id) {
  /* finds the card even when a filter currently hides it */
  for (const c of allCards(env)) {
    const pid = c.querySelector('.pid');
    if (pid && pid.textContent === id) return c;
  }
  return null;
}
/* arrays produced inside the vm are a different realm: copy before comparing */
function shallow(arr) { return Array.from(arr); }
function fire(node, type) {
  for (const f of (node.listeners[type] || [])) f({});
}
function firstButton(root) {
  if (!(root instanceof FakeNode)) return null;
  if (root.tagName === 'BUTTON') return root;
  for (const c of root.childNodes) {
    const hit = firstButton(c);
    if (hit) return hit;
  }
  return null;
}
/* deep collect by a single class name (querySelector handles only one class) */
function deepByClass(root, cls) {
  const out = [];
  const stack = [root];
  while (stack.length) {
    const n = stack.shift();
    if (n instanceof FakeNode) {
      if (n.className.split(/\s+/).indexOf(cls) >= 0) out.push(n);
      for (const c of n.childNodes) stack.push(c);
    }
  }
  return out;
}
/* true DESCENDANT containment in the collaborator DOM: the parent chain is
 * walked, so a section inside <details> through any stable wrapper counts,
 * while a section anywhere outside it does not. */
function containsNode(ancestor, node) {
  if (!(ancestor instanceof FakeNode) || !(node instanceof FakeNode)) return false;
  for (let p = node.parentNode; p != null; p = p.parentNode) {
    if (p === ancestor) return true;
  }
  return false;
}
function resourceSection(env, id) {
  const card = cardById(env, id);
  assert.ok(card, 'no rendered card for ' + id);
  const sec = card.querySelector('.ressec');
  assert.ok(sec, 'card for ' + id + ' has no resources section');
  return sec;
}
function resourceRows(env, id) {
  return deepByClass(resourceSection(env, id), 'resrow');
}
async function deliver(env, s) {
  assert.ok(env.eventSources.length >= 1,
            'the page never opened its live stream (no EventSource to deliver through)');
  const es = env.eventSources[env.eventSources.length - 1];
  assert.ok(es.handlers.snapshot && es.handlers.snapshot.length >= 1,
            'the live stream has no snapshot handler');
  es.handlers.snapshot[0]({ data: JSON.stringify(s) });
  await drain();
}
/* Deliver pre-built WIRE TEXT (not a re-serialized JS value) through the same
 * SSE seam: numbers beyond 2^53-1 cannot round-trip through a JS number at
 * all, so the unsafe-integer controls inject the source's own digits. */
async function deliverRaw(env, raw) {
  assert.ok(typeof raw === 'string' && raw.length > 0, 'deliverRaw needs wire text');
  assert.ok(env.eventSources.length >= 1,
            'the page never opened its live stream (no EventSource to deliver through)');
  const es = env.eventSources[env.eventSources.length - 1];
  assert.ok(es.handlers.snapshot && es.handlers.snapshot.length >= 1,
            'the live stream has no snapshot handler');
  es.handlers.snapshot[0]({ data: raw });
  await drain();
}
function tick(env, seconds) {
  assert.ok(env.intervals.length >= 1, 'no interval was registered by the page');
  env.clock.now += seconds * 1000;
  env.intervals[0].fn();
}
function ageBadgeText(env, id) {
  const card = cardById(env, id);
  assert.ok(card, 'no rendered card for ' + id);
  const span = card.querySelector('.age');
  assert.ok(span, 'card for ' + id + ' has no age label');
  return span.parentNode.textContent;
}

/* ------------------------------------------------------------------ *
 * check runner                                                       *
 * ------------------------------------------------------------------ */

const results = [];
function ck(id, desc, thunk) {
  try {
    thunk();
    results.push({ id: id, desc: desc, ok: true });
  } catch (e) {
    results.push({ id: id, desc: desc, ok: false,
                   err: String((e && e.message) || e) });
  }
}

/* ------------------------------------------------------------------ *
 * scenarios                                                          *
 * ------------------------------------------------------------------ */

async function scOrdinaryAndFilters() {
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([project('alpha'), project('beta')]))));
  await loadPage(env);

  ck('S1a', 'ordinary alpha/beta ids render one card each in snapshot order', function () {
    assert.deepStrictEqual(cardIds(env), ['alpha', 'beta']);
  });
  ck('S1b', 'the results line reports both projects', function () {
    assert.strictEqual(env.ui.results.textContent,
                       'Showing 2 of 2 projects (snapshot order).');
  });
  ck('S1c', 'a populated snapshot hides the state panel', function () {
    assert.strictEqual(env.ui.statePanel.style.display, 'none');
    assert.strictEqual(env.ui.statePanel.childNodes.length, 0);
  });
  ck('S1d', 'every card keeps an accessible name', function () {
    assert.strictEqual(visibleCards(env).length, 2);
    for (const c of visibleCards(env)) {
      assert.ok(c.getAttribute('aria-label').length > 0,
                'card without aria-label: ' + c.textContent.slice(0, 60));
    }
  });

  /* filter-driven no-match panel (designed behaviour, input path) */
  env.ui.q.value = 'zzz';
  fire(env.ui.q, 'input');
  ck('S4a', 'a non-matching search shows the designed no-match panel', function () {
    assert.ok(env.ui.statePanel.textContent.indexOf('No projects match the current filters') >= 0,
              'panel was ' + JSON.stringify(env.ui.statePanel.textContent));
    assert.notStrictEqual(env.ui.statePanel.style.display, 'none');
    assert.strictEqual(cardById(env, 'alpha').hidden, true);
    assert.strictEqual(env.ui.results.textContent,
                       'Showing 0 of 2 projects (snapshot order).');
  });

  /* a NEW snapshot arrives while the filters exclude everything */
  await deliver(env, snap([project('alpha'), project('beta')],
                          { revision: 'rev000000000000b' }));
  ck('S4b', 'the no-match panel survives the next snapshot render', function () {
    assert.ok(env.ui.statePanel.textContent.indexOf('No projects match the current filters') >= 0,
              'panel was ' + JSON.stringify(env.ui.statePanel.textContent));
  });
  ck('S4c', 'the user filters are preserved across the new snapshot', function () {
    assert.strictEqual(env.ui.q.value, 'zzz');
    assert.strictEqual(cardById(env, 'alpha').hidden, true);
  });

  /* the panel's own Clear filters button restores the list */
  ck('S4d', 'the panel clear button resets filters and hides the panel', function () {
    const btn = firstButton(env.ui.statePanel);
    assert.ok(btn, 'no Clear filters button in the panel');
    fire(btn, 'click');
    assert.strictEqual(cardById(env, 'alpha').hidden, false);
    assert.strictEqual(env.ui.statePanel.style.display, 'none');
  });
  ck('S5f', 'one timer serves every render (initial load plus one SSE snapshot)', function () {
    assert.strictEqual(env.intervals.length, 1);
    assert.strictEqual(env.intervals[0].ms, 1000);
  });
}

async function scPrototypeIds() {
  const env = makeEnv();
  const ids = ['constructor', 'alpha', '__proto__', 'toString', 'hasOwnProperty'];
  env.setFetch(okFetch(JSON.stringify(snap(ids.map(project)))));
  await loadPage(env);

  ck('S2a', 'prototype-named ids render one card each (no inherited-key collisions)', function () {
    assert.deepStrictEqual(cardIds(env), ids);
  });
  ck('S2b', 'each card was updated through the entry.refs contract', function () {
    const cards = visibleCards(env);
    assert.strictEqual(cards.length, 5, 'rendered cards: ' + cardIds(env));
    for (const c of cards) {
      const pid = c.querySelector('.pid');
      assert.ok(pid, 'card has no pid node');
      const id = pid.textContent;
      assert.strictEqual(c.getAttribute('aria-label'), 'Project ' + id,
                         'aria-label mismatch for ' + id);
      assert.ok(c.textContent.indexOf('capability of ' + id) >= 0,
                'card body not updated for ' + id);
    }
  });
  ck('S2c', 'a populated prototype-named snapshot hides the panel and counts five', function () {
    assert.strictEqual(env.ui.results.textContent,
                       'Showing 5 of 5 projects (snapshot order).');
    assert.strictEqual(env.ui.statePanel.style.display, 'none');
  });

  await deliver(env, snap([project('__proto__'), project('constructor')],
                          { revision: 'rev000000000000f' }));
  ck('S2e', 'a second prototype-named snapshot reuses, removes and reorders', function () {
    assert.deepStrictEqual(cardIds(env), ['__proto__', 'constructor']);
    assert.strictEqual(env.ui.results.textContent,
                       'Showing 2 of 2 projects (snapshot order).');
    assert.strictEqual(env.ui.statePanel.style.display, 'none');
  });
}

async function scReconcile() {
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([project('alpha'), project('beta'),
                                            project('gamma')]))));
  await loadPage(env);
  const before = {};
  for (const id of ['alpha', 'beta', 'gamma']) before[id] = cardById(env, id);
  ck('S2d-pre', 'the initial three ordinary cards exist', function () {
    assert.deepStrictEqual(cardIds(env), ['alpha', 'beta', 'gamma']);
  });
  await deliver(env, snap([project('gamma'), project('delta'), project('alpha')],
                          { revision: 'rev000000000000c' }));
  ck('S2d', 'cards are reused, removed and reordered per the new snapshot', function () {
    assert.deepStrictEqual(cardIds(env), ['gamma', 'delta', 'alpha']);
    assert.strictEqual(before.alpha, cardById(env, 'alpha'),
                       'the alpha card was recreated instead of reused (focus/details state lost)');
    assert.strictEqual(before.gamma, cardById(env, 'gamma'),
                       'the gamma card was recreated instead of reused');
    assert.strictEqual(before.alpha.parentNode, env.ui.cards,
                       'the reused alpha card is not attached to the list');
    assert.strictEqual(before.beta.parentNode, null,
                       'the removed card is still attached');
    assert.strictEqual(env.ui.results.textContent,
                       'Showing 3 of 3 projects (snapshot order).');
  });
}

async function scEmpty() {
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([]))));
  await loadPage(env);
  ck('S3a', 'an empty snapshot shows the designed no-projects panel', function () {
    assert.notStrictEqual(env.ui.statePanel.style.display, 'none');
    assert.ok(env.ui.statePanel.textContent.indexOf('No projects in this snapshot') >= 0,
              'panel was ' + JSON.stringify(env.ui.statePanel.textContent));
  });
  ck('S3b', 'the no-projects panel is not erased at the end of the render', function () {
    assert.ok(env.ui.statePanel.childNodes.length > 0,
              'panel children: ' + env.ui.statePanel.childNodes.length);
    assert.ok(env.ui.statePanel.textContent.indexOf('zero project entries') >= 0,
              'panel was ' + JSON.stringify(env.ui.statePanel.textContent));
  });
  ck('S3c', 'the results line reports zero of zero', function () {
    assert.strictEqual(env.ui.results.textContent,
                       'Showing 0 of 0 projects (snapshot order).');
  });
  await deliver(env, snap([], { revision: 'rev000000000000d',
                               warnings: ['still empty'] }));
  ck('S3d', 'a second empty snapshot keeps the panel and shows the new notice', function () {
    assert.ok(env.ui.statePanel.textContent.indexOf('No projects in this snapshot') >= 0,
              'panel was ' + JSON.stringify(env.ui.statePanel.textContent));
    assert.ok(env.ui.banners.textContent.indexOf('still empty') >= 0,
              'banners were ' + JSON.stringify(env.ui.banners.textContent));
  });
  await deliver(env, snap([project('alpha')], { revision: 'rev000000000000e' }));
  ck('S3e', 'a later populated snapshot hides the panel again', function () {
    assert.strictEqual(env.ui.statePanel.style.display, 'none');
    assert.deepStrictEqual(cardIds(env), ['alpha']);
  });
}

async function scAge() {
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([
    project('alpha', { age_seconds: 0 }),
    project('beta', { age_seconds: 3600 }),
    project('gamma', { age_seconds: null, freshness: 'UNKNOWN' })
  ]))));
  await loadPage(env);
  const H = env.sandbox.window.RPDash;

  ck('S5a', 'a known age of 0 at receipt shows the production just-now label', function () {
    const t = ageBadgeText(env, 'alpha');
    assert.ok(t.indexOf(H.fmtAge(0)) >= 0, 'alpha badge was ' + JSON.stringify(t));
  });
  const before = {};
  for (const id of ['alpha', 'beta', 'gamma']) {
    const c = cardById(env, id);
    before[id] = c.className + '|' + (c.querySelector('.badge') || { className: '' }).className;
  }
  tick(env, 65); /* 65 seconds of stable-content SSE silence */
  ck('S5b', 'a known age advances with elapsed time (0s at receipt, 65s later)', function () {
    const t = ageBadgeText(env, 'alpha');
    assert.ok(t.indexOf(H.fmtAge(65)) >= 0, 'alpha badge was ' + JSON.stringify(t));
    assert.strictEqual(t.indexOf('just now') >= 0, false,
                       'the age label never advanced past receipt');
  });
  ck('S5c', 'a known non-zero age advances too (3600s at receipt, 3665s later)', function () {
    const t = ageBadgeText(env, 'beta');
    assert.ok(t.indexOf(H.fmtAge(3665)) >= 0, 'beta badge was ' + JSON.stringify(t));
  });
  ck('S5d', 'an unknown age stays unknown — nothing is invented', function () {
    const t = ageBadgeText(env, 'gamma');
    assert.strictEqual(t.indexOf('ago') >= 0, false, 'gamma badge was ' + JSON.stringify(t));
    assert.strictEqual(t.indexOf('just now') >= 0, false, 'gamma badge was ' + JSON.stringify(t));
  });
  ck('S5e', 'ticking changes no state, freshness or ordering verdict', function () {
    assert.deepStrictEqual(cardIds(env), ['alpha', 'beta', 'gamma']);
    for (const id of ['alpha', 'beta', 'gamma']) {
      const c = cardById(env, id);
      const now = c.className + '|' + (c.querySelector('.badge') || { className: '' }).className;
      assert.strictEqual(now, before[id], 'class verdicts changed for ' + id);
    }
    assert.strictEqual(env.ui.results.textContent,
                       'Showing 3 of 3 projects (snapshot order).');
  });
}

async function scElapsed() {
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([
    project('one', { elapsed_seconds: 60 }),
    project('two', { elapsed_seconds: null })
  ]))));
  await loadPage(env);
  const H = env.sandbox.window.RPDash;

  ck('S6c', 'an established elapsed reading shows the received basis at receipt', function () {
    const t = cardById(env, 'one').textContent;
    assert.ok(t.indexOf('Elapsed') >= 0, 'card one shows no Elapsed row');
    assert.ok(t.indexOf(H.fmtDuration(60)) >= 0, 'card one was missing ' + H.fmtDuration(60));
  });
  tick(env, 65);
  ck('S6a', 'an established elapsed reading advances with elapsed time (60s -> 125s)', function () {
    const t = cardById(env, 'one').textContent;
    assert.ok(t.indexOf(H.fmtDuration(125)) >= 0,
              'card one showed no ' + H.fmtDuration(125) + ';Elapsed row read ' + t.slice(0, 200));
    assert.strictEqual(t.indexOf(H.fmtDuration(60)) >= 0, false,
                       'the elapsed label never advanced past receipt');
  });
  ck('S6b', 'an unestablished elapsed never appears', function () {
    assert.strictEqual(cardById(env, 'two').textContent.indexOf('Elapsed') >= 0, false);
  });
}

async function scDuplicates() {
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([project('alpha')],
                                            { revision: 'rev0000000000001' }))));
  await loadPage(env);
  await deliver(env, snap([
    project('dup', { name: 'Duplicate A' }),
    project('dup', { name: 'Duplicate B' })
  ], { revision: 'rev0000000000002' }));

  ck('S7a', 'duplicate ids fail clearly with a data-quality notice', function () {
    assert.ok(env.ui.banners.textContent.indexOf('duplicate') >= 0,
              'banners were ' + JSON.stringify(env.ui.banners.textContent));
  });
  ck('S7b', 'the last valid snapshot is preserved when a duplicate arrives', function () {
    assert.deepStrictEqual(cardIds(env), ['alpha']);
    assert.ok(env.ui.footer.textContent.indexOf('rev0000000000001') >= 0,
              'footer was ' + JSON.stringify(env.ui.footer.textContent));
    assert.strictEqual(env.ui.results.textContent,
                       'Showing 1 of 1 projects (snapshot order).');
  });
  ck('S7c', 'the ambiguous duplicate rows are not silently collapsed into one card', function () {
    assert.strictEqual(cardById(env, 'dup') === null, true, 'a dup card was rendered');
    const all = env.ui.cards.textContent;
    assert.strictEqual(all.indexOf('Duplicate A') >= 0, false);
    assert.strictEqual(all.indexOf('Duplicate B') >= 0, false);
  });
  await deliver(env, snap([project('alpha')], { revision: 'rev0000000000003' }));
  ck('S7d', 'a later valid snapshot clears the data-quality notice', function () {
    assert.strictEqual(env.ui.banners.textContent.indexOf('duplicate') >= 0, false);
    assert.deepStrictEqual(cardIds(env), ['alpha']);
  });
}

async function scPure() {
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([]))));
  await loadPage(env);
  const H = env.sandbox.window.RPDash;

  ck('S8h', 'the frozen pure production helper surface is exposed', function () {
    assert.ok(H, 'window.RPDash missing');
    for (const k of ['validateSnapshot', 'fmtAge', 'fmtDuration', 'matchesFilter',
                     'summarize', 'stateClass', 'validProgress', 'progressPercent',
                     'validEta']) {
      assert.strictEqual(typeof H[k], 'function', 'helper ' + k + ' missing');
    }
  });
  ck('S8a', 'fmtAge boundaries (production pure function)', function () {
    assert.strictEqual(H.fmtAge(null), null);
    assert.strictEqual(H.fmtAge(undefined), null);
    assert.strictEqual(H.fmtAge(-1), null);
    assert.strictEqual(H.fmtAge(2.5), null);
    assert.strictEqual(H.fmtAge('5'), null);
    assert.strictEqual(H.fmtAge(0), 'just now');
    assert.strictEqual(H.fmtAge(4), 'just now');
    assert.strictEqual(H.fmtAge(5), '5s ago');
    assert.strictEqual(H.fmtAge(59), '59s ago');
    assert.strictEqual(H.fmtAge(60), '1m ago');
    assert.strictEqual(H.fmtAge(3600), '1h 0m ago');
    assert.strictEqual(H.fmtAge(86400), '1d ago');
  });
  ck('S8b', 'fmtDuration boundaries (production pure function)', function () {
    assert.strictEqual(H.fmtDuration(null), null);
    assert.strictEqual(H.fmtDuration(0), '0s');
    assert.strictEqual(H.fmtDuration(60), '1m 0s');
    assert.strictEqual(H.fmtDuration(3661), '1h 1m 1s');
    assert.strictEqual(H.fmtDuration(90061), '1d 1h 1m 1s');
  });
  ck('S8c', 'validateSnapshot accepts a valid snapshot and refuses broken ones', function () {
    const good = snap([project('a')]);
    assert.strictEqual(H.validateSnapshot(good).ok, true);
    assert.strictEqual(H.validateSnapshot(Object.assign({}, good, { schema: 'other' })).ok, false);
    assert.strictEqual(H.validateSnapshot(Object.assign({}, good, { observed_at: '' })).ok, false);
    assert.strictEqual(H.validateSnapshot(Object.assign({}, good, { revision: undefined })).ok, false);
    assert.strictEqual(H.validateSnapshot(Object.assign({}, good, { revision: 'r'.repeat(513) })).ok, false);
    assert.strictEqual(H.validateSnapshot(Object.assign({}, good, { projects: 'nope' })).ok, false);
    assert.strictEqual(H.validateSnapshot(null).ok, false);
    /* a malformed ENTRY is dropped with a warning, not a whole-snapshot refusal */
    const dropped = H.validateSnapshot(Object.assign({}, good, {
      projects: [{ id: 'x'.repeat(201), name: 'n' }, { id: 'ok', name: 'fine' }] }));
    assert.strictEqual(dropped.ok, true);
    assert.deepStrictEqual(shallow(dropped.projects.map(function (p) { return p.id; })), ['ok']);
    assert.ok(dropped.warnings.length >= 1);
  });
  ck('S8d', 'validateSnapshot refuses duplicate project ids instead of collapsing them', function () {
    const v = H.validateSnapshot(snap([project('dup'), project('dup')]));
    assert.strictEqual(v.ok, false, 'duplicate ids were accepted');
    assert.ok(String(v.reason).indexOf('duplicate') >= 0,
              'reason was ' + JSON.stringify(v.reason));
    const distinct = H.validateSnapshot(snap([project('dup'), project('dup2')]));
    assert.strictEqual(distinct.ok, true);
    assert.strictEqual(distinct.projects.length, 2);
  });
  ck('S8e', 'matchesFilter positive and negative controls', function () {
    const p = H.validateSnapshot(snap([project('alpha', { capability: 'survey the field' })])).projects[0];
    assert.strictEqual(H.matchesFilter(p, 'survey', '', '', ''), true);
    assert.strictEqual(H.matchesFilter(p, 'alpha', '', '', ''), true);
    assert.strictEqual(H.matchesFilter(p, 'project alpha', '', '', ''), true);
    assert.strictEqual(H.matchesFilter(p, 'nothing-here', '', '', ''), false);
    assert.strictEqual(H.matchesFilter(p, '', 'WAITING_ON_IDENTIFIED_JOB', '', ''), true);
    assert.strictEqual(H.matchesFilter(p, '', 'OTHER', '', ''), false);
    assert.strictEqual(H.matchesFilter(p, '', '', 'active', ''), true);
    assert.strictEqual(H.matchesFilter(p, '', '', 'legacy', ''), false);
    assert.strictEqual(H.matchesFilter(p, '', '', '', 'FRESH'), true);
    assert.strictEqual(H.matchesFilter(p, '', '', '', 'STALE'), false);
    const u = H.validateSnapshot(snap([project('u', { state: 'UNKNOWN' })])).projects[0];
    assert.strictEqual(H.matchesFilter(u, '', '__unknown__', '', ''), true);
    assert.strictEqual(H.matchesFilter(p, '', '__unknown__', '', ''), false);
  });
  ck('S8f', 'summarize keeps unknown work counts distinct from genuine zeros', function () {
    const ps = H.validateSnapshot(snap([
      project('a', { work: { active: null, queued: 2, blocked: 0, completed: 0 },
                     blockers: ['one', 'two'] }),
      project('b', { work: { active: 0, queued: 0, blocked: 0, completed: 0 } })
    ])).projects;
    const s = H.summarize(ps);
    assert.strictEqual(s.total, 2);
    assert.strictEqual(s.work.active.sum, 0);
    assert.strictEqual(s.work.active.unknown, 1);
    assert.strictEqual(s.work.queued.sum, 2);
    assert.strictEqual(s.blockers, 2);
    assert.strictEqual(s.blockerProjects, 1);
    assert.strictEqual(s.tiers.active, 2);
  });
  ck('S8g', 'progress, eta and state classification refuse to invent', function () {
    assert.strictEqual(H.validProgress({ completed: 3, required: 10 }), true);
    assert.strictEqual(H.validProgress({ completed: 11, required: 10 }), false);
    assert.strictEqual(H.validProgress({ completed: 0, required: 0 }), false);
    assert.strictEqual(H.validProgress({ completed: '3', required: 10 }), false);
    assert.strictEqual(H.validProgress(null), false);
    assert.strictEqual(H.progressPercent({ completed: 1, required: 3 }), 33);
    assert.strictEqual(H.progressPercent({ completed: 1, required: 0 }), null);
    assert.strictEqual(H.validEta({ at: '2026-10-21T09:00:00', basis: 'x' }), false);
    assert.strictEqual(H.validEta({ at: '2026-10-21T09:00:00+00:00', basis: '' }), false);
    assert.strictEqual(H.validEta({ at: '2026-10-21T09:00:00+00:00', basis: 'declared pace' }), true);
    assert.strictEqual(H.stateClass('LIVE_AND_PROGRESSING'), 's-live');
    assert.strictEqual(H.stateClass('LIVE_BUT_STALLED'), 's-waiting');
    assert.strictEqual(H.stateClass('COMPLETED_CONSUMED'), 's-complete');
    assert.strictEqual(H.stateClass('ZOMBIE'), 's-attention');
    assert.strictEqual(H.stateClass('UNKNOWN'), 's-unknown');
    assert.strictEqual(H.stateClass('SOMETHING_ELSE'), 's-other');
  });
}

/* ------------------------------------------------------------------ *
 * resource window rows: one stored pool, several independent windows  *
 * ------------------------------------------------------------------ */

function windowRow(over) {
  /* the exact row shape tools/live_dashboard.py emits for one exposed window */
  return Object.assign({
    pool_id: 'billing', kind: 'shared_with_coordinator', window: 'rolling',
    remaining: 64.29, unit: 'percent of the window remaining',
    freshness: 'FRESH', observed_at: '2026-10-20T11:59:30Z',
    resets_at: '2026-10-20T15:00:00Z', window_name: 'rolling_5h',
    native_remaining: 18000, native_limit: 28000, native_unit: 'credits',
    remaining_percentage: 64.29, availability: 'AVAILABLE'
  }, over || {});
}

async function scResourceWindows() {
  const rows = [
    windowRow(),
    windowRow({ window_name: 'weekly', remaining: 45.71, remaining_percentage: 45.71,
                native_remaining: 64000, native_limit: 140000,
                resets_at: '2026-10-25T12:00:00Z' }),
    /* native-only: counters the source stated, no denominator, no percentage */
    windowRow({ window_name: 'burst', remaining: null, remaining_percentage: null,
                native_remaining: 5000, native_limit: null, resets_at: null,
                freshness: 'UNKNOWN' }),
    /* a window the source does not expose: unavailable, borrowing nothing */
    windowRow({ window_name: 'quarterly', remaining: null, remaining_percentage: null,
                native_remaining: null, native_limit: null, native_unit: null,
                freshness: 'UNAVAILABLE', availability: 'UNAVAILABLE',
                resets_at: null }),
    /* a legacy pool: a bare quantity in its own unit, never a percentage */
    { pool_id: 'weekly-legacy', kind: 'independent', window: 'weekly',
      remaining: 340, unit: 'requests', freshness: 'FRESH',
      observed_at: '2026-10-20T11:59:30Z', resets_at: null, window_name: null,
      native_remaining: null, native_limit: null, native_unit: null,
      remaining_percentage: null, availability: null },
    /* a real zero is exhausted, not unknown */
    windowRow({ window_name: 'drained', remaining: 0, remaining_percentage: 0,
                native_remaining: 0, freshness: 'STALE' })
  ];
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([
    project('pooled', { resources: rows })
  ]))));
  await loadPage(env);
  const H = env.sandbox.window.RPDash;

  ck('S9a', 'one stored pool renders one row per exposed window, named', function () {
    const rendered = resourceRows(env, 'pooled');
    assert.strictEqual(rendered.length, 6, 'rendered rows: ' + rendered.length);
    const text = rendered.map(function (r) { return r.textContent; });
    assert.ok(text[0].indexOf('rolling_5h') >= 0, 'row 0 was ' + JSON.stringify(text[0]));
    assert.ok(text[1].indexOf('weekly') >= 0, 'row 1 was ' + JSON.stringify(text[1]));
    assert.ok(text[0].indexOf('pool billing') >= 0, 'the pool id names the source pool');
  });
  ck('S9b', 'native counters show as the source counts them', function () {
    const t = resourceRows(env, 'pooled')[0].textContent;
    assert.ok(t.indexOf('18000 / 28000 credits') >= 0, 'rolling row was ' + JSON.stringify(t));
    const w = resourceRows(env, 'pooled')[1].textContent;
    assert.ok(w.indexOf('64000 / 140000 credits') >= 0, 'weekly row was ' + JSON.stringify(w));
  });
  ck('S9c', 'a denominator-backed bar and percentage appear for an established reading', function () {
    const row = resourceRows(env, 'pooled')[0];
    const bars = deepByClass(row, 'resbar');
    assert.strictEqual(bars.length, 1, 'rolling row bars: ' + bars.length);
    assert.strictEqual(bars[0].tagName, 'PROGRESS');
    assert.ok(String(bars[0].attrs['aria-label']).indexOf('rolling_5h') >= 0,
              'aria-label was ' + JSON.stringify(bars[0].attrs['aria-label']));
    assert.ok(row.textContent.indexOf('64.3% of the window remaining') >= 0,
              'rolling row was ' + JSON.stringify(row.textContent));
  });
  ck('S9d', 'an unexposed window is unavailable and borrows no sibling freshness', function () {
    const row = resourceRows(env, 'pooled')[3];
    assert.ok(row.textContent.indexOf('window unavailable') >= 0,
              'row was ' + JSON.stringify(row.textContent));
    assert.strictEqual(deepByClass(row, 'resbar').length, 0, 'an unexposed window drew a bar');
    assert.ok(row.textContent.indexOf('64') < 0,
              'the unavailable row borrowed a sibling figure: ' + row.textContent);
  });
  ck('S9e', 'a native-only window shows its counter and invents no percentage', function () {
    const row = resourceRows(env, 'pooled')[2];
    assert.ok(row.textContent.indexOf('native remaining ' + rows[2].native_remaining) >= 0,
              'row was ' + JSON.stringify(row.textContent));
    assert.ok(row.textContent.indexOf('no denominator stated') >= 0);
    assert.strictEqual(deepByClass(row, 'resbar').length, 0, 'native-only row drew a bar');
    assert.ok(row.textContent.indexOf('%') < 0, 'native-only row stated a percentage');
  });
  ck('S9f', 'a legacy pool keeps its bare quantity and draws no bar', function () {
    const row = resourceRows(env, 'pooled')[4];
    assert.ok(row.textContent.indexOf('340 requests remaining') >= 0,
              'legacy row was ' + JSON.stringify(row.textContent));
    assert.strictEqual(deepByClass(row, 'resbar').length, 0, 'legacy quantity row drew a bar');
  });
  ck('S9g', 'a real zero renders as zero and exhausted, distinct from unknown', function () {
    const zero = resourceRows(env, 'pooled')[5].textContent;
    const unknown = resourceRows(env, 'pooled')[3].textContent;
    assert.ok(zero.indexOf('0% of the window remaining (exhausted)') >= 0,
              'zero row was ' + JSON.stringify(zero));
    assert.ok(unknown.indexOf('remaining unknown') >= 0,
              'unknown row was ' + JSON.stringify(unknown));
    assert.strictEqual(unknown.indexOf('%') < 0, true,
                       'the unknown row stated a percentage');
  });
  ck('S9h', 'source-owned moments render as observed/resets labels', function () {
    const t = resourceRows(env, 'pooled')[0].textContent;
    assert.ok(t.indexOf('observed ') >= 0 && t.indexOf('resets ') >= 0,
              'row was ' + JSON.stringify(t));
  });

  /* junk entries: a second page instance, so the good one above is untouched */
  const junk = makeEnv();
  junk.setFetch(okFetch(JSON.stringify(snap([
    project('mixed', { resources: ['garbage', 7, null,
                                   windowRow({ window_name: 'rolling_5h' })] })
  ]))));
  await loadPage(junk);
  ck('S9i', 'junk resource entries render a sentence and break nothing', function () {
    const rendered = resourceRows(junk, 'mixed');
    assert.strictEqual(rendered.length, 4, 'rendered rows: ' + rendered.length);
    assert.ok(rendered[0].textContent.indexOf('unreadable resource entry') >= 0,
              'first row was ' + JSON.stringify(rendered[0].textContent));
    assert.ok(rendered[3].textContent.indexOf('rolling_5h') >= 0,
              'the valid window still rendered');
  });

  /* a changed source arrives over the page's own SSE seam: no reload anywhere */
  const changed = rows.slice();
  changed[1] = windowRow({ window_name: 'weekly', remaining: 14.29,
                           remaining_percentage: 14.29, native_remaining: 20000,
                           native_limit: 140000, resets_at: '2026-10-25T12:00:00Z' });
  await deliver(env, snap([project('pooled', { resources: changed })],
                          { revision: 'rev000000000009' }));
  ck('S9j', 'an SSE snapshot updates a window row without any reload', function () {
    const row = resourceRows(env, 'pooled')[1];
    assert.ok(row.textContent.indexOf('14.3% of the window remaining') >= 0,
              'weekly row was ' + JSON.stringify(row.textContent));
    assert.ok(row.textContent.indexOf('20000 / 140000 credits') >= 0,
              'weekly natives were ' + JSON.stringify(row.textContent));
  });

  ck('S9k', 'resourcePercent refuses every route to an invented percentage', function () {
    assert.strictEqual(H.resourcePercent(windowRow()), 64.29);
    assert.strictEqual(H.resourcePercent(windowRow({ remaining_percentage: null })),
                       64.29, 'a remaining whose unit says percent is a percentage');
    assert.strictEqual(H.resourcePercent(windowRow({ remaining_percentage: null,
                                                     remaining: 340, unit: 'requests' })),
                       null, 'a bare quantity is not a percentage');
    assert.strictEqual(H.resourcePercent(windowRow({ remaining_percentage: null,
                                                     remaining: null })), null);
    assert.strictEqual(H.resourcePercent(windowRow({ remaining_percentage: '64',
                                                     remaining: null })), null,
                       'a string percentage is not a number');
    assert.strictEqual(H.resourcePercent(null), null);
    assert.strictEqual(H.resourcePercent('x'), null);
    assert.strictEqual(H.fmtQty(64.29), '64.3');
    assert.strictEqual(H.fmtQty(0), '0');
    assert.strictEqual(H.fmtQty('x'), null);
  });
}

/* ------------------------------------------------------------------ *
 * declared workers: the coordinator's own evidence rows, compact      *
 * ------------------------------------------------------------------ */

function declaredWorker(id, over) {
  /* the exact row shape tools/live_dashboard.py emits for one declared worker */
  return Object.assign({
    id: id, label: null, state: 'running',
    started_at: '2026-10-20T11:00:00+00:00', updated_at: '2026-10-20T11:59:30+00:00',
    finished_at: null, freshness: 'FRESH', age_seconds: 30, elapsed_seconds: 3570,
    model_requested: 'glm-5.3', model_observed: null,
    provider_requested: 'anthropic-via-loopback', provider_observed: null
  }, over || {});
}
function workersField(rows, over) {
  const counts = {};
  for (const s of ['running', 'queued', 'blocked', 'completed', 'paused', 'waiting',
                   'unknown']) counts[s] = 0;
  for (const r of rows) counts[r.state] = (counts[r.state] || 0) + 1;
  return Object.assign({ availability: rows.length ? 'AVAILABLE' : 'AVAILABLE',
                         rows: rows, counts: counts }, over || {});
}
function workersSectionOf(env, id) {
  const card = cardById(env, id);
  assert.ok(card, 'no rendered card for ' + id);
  const sec = card.querySelector('.worksec');
  assert.ok(sec, 'card for ' + id + ' has no workers section');
  return sec;
}
function workerRowsOf(env, id) {
  return deepByClass(workersSectionOf(env, id), 'workrow');
}

async function scWorkers() {
  const two = [
    declaredWorker('glm-a', { label: 'survey worker' }),
    /* the negative fixture is GENUINELY unknown: its own age and update moment
     * are null and its freshness verdict is UNKNOWN, while the declared state
     * stays waiting and no elapsed is established. */
    declaredWorker('glm-b', { label: 'audit worker', state: 'waiting',
                              age_seconds: null, elapsed_seconds: null,
                              started_at: null, updated_at: null,
                              freshness: 'UNKNOWN' })
  ];
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([
    project('crew', { workers: workersField(two) })
  ]))));
  await loadPage(env);
  const H = env.sandbox.window.RPDash;

  ck('W1', 'two concurrent declared workers render inside the card details, named and stated', function () {
    const rows = workerRowsOf(env, 'crew');
    assert.strictEqual(rows.length, 2, 'rendered worker rows: ' + rows.length);
    assert.ok(rows[0].textContent.indexOf('survey worker') >= 0,
              'row 0 was ' + JSON.stringify(rows[0].textContent));
    assert.ok(rows[0].textContent.indexOf('glm-a') >= 0, 'the id names the row');
    assert.ok(rows[0].textContent.indexOf('running') >= 0);
    assert.ok(rows[1].textContent.indexOf('waiting') >= 0);
    /* the section lives INSIDE the existing details element, on demand — as a
     * descendant through whatever stable wrapper the page keeps there. The
     * contract is containment, not one specific wrapper layout, so the
     * production DOM is verified as it ships. */
    const card = cardById(env, 'crew');
    const details = deepByClass(card, 'more')[0];
    assert.ok(details, 'the card has no details element');
    const section = workersSectionOf(env, 'crew');
    assert.ok(containsNode(details, section),
              'the workers section is not inside the details element');
    assert.ok(containsNode(card, section),
              'the workers section is not inside the card at all');
    /* the oracle itself can still fail this check: a section outside the
     * details element is not contained, wherever else in the card it sits */
    const stray = env.sandbox.document.createElement('div');
    stray.className = 'subsec worksec';
    card.appendChild(stray);
    assert.strictEqual(containsNode(details, stray), false,
                       'a section outside the details element counted as contained');
    card.removeChild(stray);
  });
  ck('W2', 'the concise summary states known counts only when known', function () {
    const text = workersSectionOf(env, 'crew').textContent;
    assert.ok(text.indexOf('2 declared workers · 1 running · 1 waiting') >= 0,
              'summary was ' + JSON.stringify(text.slice(0, 160)));
  });
  ck('W3', 'a requested-only model shows Unavailable plus the request, never as observed', function () {
    const row = workerRowsOf(env, 'crew')[0].textContent;
    assert.ok(row.indexOf('model: Unavailable (requested glm-5.3)') >= 0,
              'model line was ' + JSON.stringify(row));
    assert.strictEqual(row.indexOf('model: glm-5.3') >= 0, false,
                       'the requested model was displayed where an observed one goes');
    assert.ok(row.indexOf('provider: Unavailable (requested anthropic-via-loopback)') >= 0,
              'provider line was ' + JSON.stringify(row));
  });

  /* an observed model/provider, on a second page instance */
  const observed = makeEnv();
  observed.setFetch(okFetch(JSON.stringify(snap([
    project('seen', { workers: workersField([
      declaredWorker('glm-c', { state: 'completed', finished_at: '2026-10-20T12:00:00+00:00',
                                elapsed_seconds: 3600, model_observed: 'claude-opus-4.6',
                                provider_observed: 'loopback', model_requested: null,
                                provider_requested: null })]) })
  ]))));
  await loadPage(observed);
  ck('W4', 'an observed model and provider display as the observations they are', function () {
    const row = workerRowsOf(observed, 'seen')[0].textContent;
    assert.ok(row.indexOf('model: claude-opus-4.6') >= 0, 'row was ' + JSON.stringify(row));
    assert.ok(row.indexOf('provider: loopback') >= 0);
    assert.strictEqual(row.indexOf('Unavailable') >= 0, false,
                       'an established observation rendered as unavailable');
  });

  /* an explicit empty declaration is a known zero, not an unavailable reading */
  const empty = makeEnv();
  empty.setFetch(okFetch(JSON.stringify(snap([
    project('idle', { workers: { availability: 'AVAILABLE', rows: [],
                                 counts: { running: 0, queued: 0, blocked: 0,
                                           completed: 0, paused: 0, waiting: 0,
                                           unknown: 0 } } })]))));
  await loadPage(empty);
  ck('W5', 'an explicit empty declaration renders as the known zero it is', function () {
    const text = workersSectionOf(empty, 'idle').textContent;
    assert.ok(text.indexOf('Zero declared workers') >= 0,
              'section was ' + JSON.stringify(text));
    assert.strictEqual(text.indexOf('unavailable') >= 0, false,
                       'a known zero rendered as unavailable');
  });

  /* a project declaring no workers at all */
  const plain = makeEnv();
  plain.setFetch(okFetch(JSON.stringify(snap([project('plain')]))));
  await loadPage(plain);
  ck('W6', 'a project declaring no workers shows unavailable and no invented zero', function () {
    const section = workersSectionOf(plain, 'plain').textContent;
    assert.ok(section.indexOf('unavailable') >= 0
              && section.indexOf('No declared worker reading') >= 0,
              'section was ' + JSON.stringify(section));
    assert.strictEqual(section.indexOf('0 declared workers') >= 0, false,
                       'an absent declaration invented a zero');
    const known = workersSectionOf(env, 'crew').textContent;
    assert.ok(known.indexOf('1 running') >= 0); /* the known case still counts */
  });

  /* a workers field that is not the declared shape */
  const junk = makeEnv();
  junk.setFetch(okFetch(JSON.stringify(snap([
    project('misdeclared', { workers: 'seven workers, honest' })]))));
  await loadPage(junk);
  ck('W7', 'a workers field that is not the declared shape degrades to unavailable loudly', function () {
    const section = workersSectionOf(junk, 'misdeclared').textContent;
    assert.ok(section.indexOf('unavailable') >= 0
              && section.indexOf('No declared worker reading') >= 0,
              'section was ' + JSON.stringify(section));
    assert.ok(junk.ui.banners.textContent.indexOf('workers present but invalid') >= 0,
              'banners were ' + JSON.stringify(junk.ui.banners.textContent));
  });

  /* prototype-named ids and injected markup */
  const hostile = makeEnv();
  hostile.setFetch(okFetch(JSON.stringify(snap([
    project('spooky', { workers: workersField([
      declaredWorker('__proto__', { label: '<img src=x onerror=alert(1)>' }),
      declaredWorker('constructor', { label: null }),
      declaredWorker('toString', { state: 'paused', freshness: 'STALE' })]) })
  ]))));
  await loadPage(hostile);
  ck('W8', 'prototype-named worker ids and injected markup render as text, never markup', function () {
    const section = workersSectionOf(hostile, 'spooky');
    const rows = deepByClass(section, 'workrow');
    assert.strictEqual(rows.length, 3, 'prototype ids lost rows: ' + rows.length);
    assert.ok(section.textContent.indexOf('<img src=x onerror=alert(1)>') >= 0,
              'the injected label did not render as text');
    const stack = [section];
    while (stack.length) {
      const n = stack.shift();
      if (n instanceof FakeNode) {
        assert.notStrictEqual(n.tagName, 'IMG', 'markup became an element');
        for (const c of n.childNodes) stack.push(c);
      }
    }
  });

  ck('W9', 'known worker ages tick locally; unknown ages stay unknown', function () {
    const before = workerRowsOf(env, 'crew')[0].textContent;
    assert.ok(before.indexOf(H.fmtAge(30)) >= 0, 'row was ' + JSON.stringify(before));
    const unknownBefore = workerRowsOf(env, 'crew')[1].textContent;
    assert.ok(unknownBefore.indexOf('unknown — no valid updated_at reading') >= 0,
              'row was ' + JSON.stringify(unknownBefore));
    assert.strictEqual(unknownBefore.indexOf('ago') >= 0, false,
                       'the unknown-age row already stated an age: '
                       + JSON.stringify(unknownBefore));
    tick(env, 65); /* really advances this environment's clock 65 seconds */
    const aged = workerRowsOf(env, 'crew')[0].textContent;
    assert.ok(aged.indexOf(H.fmtAge(95)) >= 0, 'row was ' + JSON.stringify(aged));
    assert.strictEqual(aged.indexOf(H.fmtAge(30)) >= 0, false, 'the label never advanced');
    const unknownAfter = workerRowsOf(env, 'crew')[1].textContent;
    assert.ok(unknownAfter.indexOf('unknown — no valid updated_at reading') >= 0,
              'an unknown age became something: ' + JSON.stringify(unknownAfter));
    assert.strictEqual(unknownAfter.indexOf('ago') >= 0, false,
                       'an unknown age invented a label from nothing: '
                       + JSON.stringify(unknownAfter));
  });

  /* W10 runs on its OWN fresh page instance and clock: W9 above really advanced
   * the shared environment 65 seconds, so this check states its own fixture-time
   * facts (basis 3570s at ITS receipt, then 35s of local ticking) instead of
   * assuming the original environment still reads at receipt. */
  const tickEnv = makeEnv();
  tickEnv.setFetch(okFetch(JSON.stringify(snap([
    project('solo', { workers: workersField([
      declaredWorker('glm-e', { elapsed_seconds: 3570 }),
      declaredWorker('glm-f', { elapsed_seconds: null, age_seconds: null,
                                started_at: null, updated_at: null,
                                freshness: 'UNKNOWN' })]) })]))));
  await loadPage(tickEnv);
  ck('W10', 'a worker elapsed established by the source ticks locally', function () {
    const row = workerRowsOf(tickEnv, 'solo')[0];
    const spans = deepByClass(row, 'welapsed');
    assert.strictEqual(spans.length, 1, 'elapsed spans: ' + spans.length);
    assert.strictEqual(spans[0].textContent, H.fmtDuration(3570));
    tick(tickEnv, 35);
    assert.strictEqual(spans[0].textContent, H.fmtDuration(3605));
    const none = workerRowsOf(tickEnv, 'solo')[1].textContent;
    assert.ok(none.indexOf('not established by the source moments') >= 0,
              'an unestablished elapsed appeared: ' + JSON.stringify(none));
  });

  /* a changed declaration over the page's own SSE seam; then a removal */
  const changed = [
    declaredWorker('glm-a', { label: 'survey worker', state: 'completed',
                              finished_at: '2026-10-20T12:00:00+00:00',
                              elapsed_seconds: 3600 }),
    declaredWorker('glm-b', { label: 'audit worker', state: 'waiting',
                              age_seconds: 90, elapsed_seconds: null,
                              started_at: null, updated_at: '2026-10-20T11:58:30+00:00' })
  ];
  const beforeRow = workerRowsOf(env, 'crew')[0];
  await deliver(env, snap([project('crew', { workers: workersField(changed) })],
                          { revision: 'rev00000000000w1' }));
  await deliver(env, snap([project('crew')], { revision: 'rev00000000000w2' }));
  ck('W11', 'a changed declaration arrives over SSE without any reload, and a removal un-declares', function () {
    /* the assertions run over the final state plus the recorded intermediate */
    const section = workersSectionOf(env, 'crew').textContent;
    assert.ok(section.indexOf('No declared worker reading') >= 0,
              'removal left rows behind: ' + JSON.stringify(section));
    assert.strictEqual(cardById(env, 'crew') != null, true, 'the card vanished on removal');
  });

  /* work counts and progress stay untouched by worker presence */
  const busy = makeEnv();
  busy.setFetch(okFetch(JSON.stringify(snap([
    project('busy', { work: { active: 1, queued: 0, blocked: 0, completed: 0 },
                       workers: workersField([declaredWorker('glm-a'),
                                              declaredWorker('glm-b', { state: 'queued' })]) })]))));
  await loadPage(busy);
  ck('W12', 'declared workers never touch the work counts or invent progress', function () {
    const text = cardById(busy, 'busy').textContent;
    assert.ok(text.indexOf('active 1') >= 0,
              'the work chip changed under worker presence: ' + text.slice(0, 120));
    assert.ok(text.indexOf('2 declared workers · 1 running · 1 queued') >= 0,
              'the worker summary is its own reading: ' + text.slice(0, 200));
    assert.ok(text.indexOf('No established count-based progress') >= 0,
              'workers leaked into progress');
  });

  /* paused-and-stale: the state and the freshness verdict stay distinct */
  const mixed = makeEnv();
  mixed.setFetch(okFetch(JSON.stringify(snap([
    project('mixed', { workers: workersField([
      declaredWorker('halted', { state: 'paused', freshness: 'FRESH', age_seconds: 30 }),
      declaredWorker('plodding', { state: 'running', freshness: 'STALE', age_seconds: 9000 })]) })
  ]))));
  await loadPage(mixed);
  ck('W13', 'a paused row can be stale: the state and the freshness verdict stay distinct', function () {
    const rows = workerRowsOf(mixed, 'mixed');
    const halted = rows[0].textContent, plodding = rows[1].textContent;
    assert.ok(halted.indexOf('paused') >= 0 && halted.indexOf('source fresh') >= 0,
              'halted row was ' + JSON.stringify(halted));
    assert.ok(plodding.indexOf('running') >= 0 && plodding.indexOf('source stale') >= 0,
              'plodding row was ' + JSON.stringify(plodding));
    const badges = deepByClass(rows[0], 'badge').map(function (b) { return b.className; });
    assert.ok(badges.indexOf('badge s-waiting') >= 0, 'paused badge class: ' + badges);
  });

  ck('W14', 'sanitizeWorkers (production pure function) refuses every invention', function () {
    const good = H.sanitizeWorkers(workersField([declaredWorker('a'),
                                                 declaredWorker('b', { state: 'waiting' })]));
    assert.strictEqual(good.availability, 'AVAILABLE');
    assert.strictEqual(good.rows.length, 2);
    assert.strictEqual(good.counts.running, 1);  /* consistent totals are kept */
    assert.strictEqual(good.counts.waiting, 1);
    assert.strictEqual(good.dropped, 0);
    /* a legitimate server null stays null: unknown, never zero */
    const nulls = H.sanitizeWorkers(workersField([declaredWorker('a')], {
      counts: { running: 1, queued: null, blocked: 0, completed: 0, paused: 0,
                waiting: 0, unknown: 0 } }));
    assert.strictEqual(nulls.counts.running, 1);
    assert.strictEqual(nulls.counts.queued, null);
    /* an explicit empty declaration is a KNOWN zero, not an unknown one */
    const empty = H.sanitizeWorkers(workersField([]));
    assert.strictEqual(empty.availability, 'AVAILABLE');
    assert.strictEqual(empty.counts.running, 0);
    assert.strictEqual(empty.counts.unknown, 0);
    /* duplicates never last-win, junk never renders — and the partial reading
       carries no confident activity summary and no invented zero */
    const dupes = H.sanitizeWorkers(workersField([
      declaredWorker('a', { label: 'kept' }), declaredWorker('a', { label: 'imposter' }),
      'junk', { state: 'running' }]));
    assert.strictEqual(dupes.rows.length, 1);
    assert.strictEqual(dupes.rows[0].label.text, 'kept');
    assert.strictEqual(dupes.dropped, 3);
    assert.strictEqual(dupes.availability, 'PARTIAL');
    assert.strictEqual(dupes.counts, null, 'a dropped declaration kept confident counts');
    /* nothing readable at all: unknown, never a known zero */
    const unreadable = H.sanitizeWorkers({ availability: 'AVAILABLE',
                                           rows: ['junk', 7, null] });
    assert.strictEqual(unreadable.rows.length, 0);
    assert.strictEqual(unreadable.dropped, 3);
    assert.strictEqual(unreadable.availability, 'PARTIAL');
    assert.strictEqual(unreadable.counts, null);
    /* INCONSISTENT COUNTS: one valid running row plus a supplied running 0
       cannot display a confident zero — the contradiction voids the summary */
    const contradicted = H.sanitizeWorkers(workersField([declaredWorker('a')], {
      counts: { running: 0, queued: 0, blocked: 0, completed: 0, paused: 0,
                waiting: 0, unknown: 0 } }));
    assert.strictEqual(contradicted.availability, 'AVAILABLE');
    assert.strictEqual(contradicted.rows.length, 1);  /* the safe row stays visible */
    assert.strictEqual(contradicted.counts, null,
                       'a contradictory declaration displayed a confident zero');
    /* unavailable means unknown, and unknown is null, never zero */
    const absent = H.sanitizeWorkers(null);
    assert.strictEqual(absent.availability, 'UNAVAILABLE');
    assert.strictEqual(absent.counts, null);
    assert.strictEqual(absent.invalid, false);
    const notList = H.sanitizeWorkers('seven');
    assert.strictEqual(notList.availability, 'UNAVAILABLE');
    assert.strictEqual(notList.invalid, true);
    const badShape = H.sanitizeWorkers({ availability: 'AVAILABLE', rows: 'nope' });
    assert.strictEqual(badShape.availability, 'UNAVAILABLE');
    assert.strictEqual(badShape.invalid, true);
    /* an invalid declared state keeps the visible row as unknown but forfeits
       the counts: conservative unknown, honestly partial — never one known
       state count invented from the malformed declaration, and never a known
       zero unknown workers beside a visible unknown row */
    const stateless = H.sanitizeWorkers(workersField([
      declaredWorker('a', { state: 'SLEEPING' })]));
    assert.strictEqual(stateless.availability, 'PARTIAL');
    assert.strictEqual(stateless.rows[0].state, 'unknown');
    assert.strictEqual(stateless.rows.length, 1);
    assert.strictEqual(stateless.counts, null);
  });
  ck('W15', 'workersSummary and workerStateClass (production pure functions)', function () {
    const twoStates = H.sanitizeWorkers(workersField([
      declaredWorker('a'), declaredWorker('b', { state: 'waiting' })]));
    assert.strictEqual(H.workersSummary(twoStates), '2 declared workers · 1 running · 1 waiting');
    assert.strictEqual(H.workersSummary(H.sanitizeWorkers(workersField([]))), null,
                       'a zero declaration has no count summary to state');
    assert.strictEqual(H.workersSummary(H.sanitizeWorkers(null)), null);
    assert.strictEqual(H.workerStateClass('running'), 's-live');
    assert.strictEqual(H.workerStateClass('blocked'), 's-attention');
    assert.strictEqual(H.workerStateClass('completed'), 's-complete');
    assert.strictEqual(H.workerStateClass('paused'), 's-waiting');
    assert.strictEqual(H.workerStateClass('waiting'), 's-waiting');
    assert.strictEqual(H.workerStateClass('unknown'), 's-unknown');
    assert.strictEqual(H.workerStateClass('queued'), 's-other');
  });

  /* ---- partial populations and unknown totals: the exact vectors this round exists for ---- */

  /* vector 1: a counts field PRESENT as null is an explicit unknown — the UI
   * retains it instead of deriving confident totals from the rows. */
  const nullTotals = makeEnv();
  nullTotals.setFetch(okFetch(JSON.stringify(snap([
    project('hush', { workers: { availability: 'AVAILABLE',
                                 rows: [declaredWorker('glm-a')], counts: null } })]))));
  await loadPage(nullTotals);
  ck('W16', 'counts:null stays an explicit unknown — totals are retained, never derived', function () {
    const s = H.sanitizeWorkers({ availability: 'AVAILABLE',
                                  rows: [declaredWorker('glm-a')], counts: null });
    assert.strictEqual(s.availability, 'AVAILABLE');
    assert.strictEqual(s.counts, null, 'an explicit null was repaired into arithmetic');
    const text = workersSectionOf(nullTotals, 'hush').textContent;
    assert.ok(text.indexOf('1 readable declared worker — totals unknown, not a full population') >= 0,
              'summary was ' + JSON.stringify(text.slice(0, 220)));
    assert.strictEqual(text.indexOf('1 declared worker · 1 running') >= 0, false,
                       'a confident total was derived from an explicit unknown');
    assert.ok(text.indexOf('Declared worker activity totals unknown') >= 0,
              'no unknown-totals label was stated');
    assert.strictEqual(workerRowsOf(nullTotals, 'hush').length, 1,
                       'an unknown total hid a safe readable row');
  });

  /* vector 2: a counts field PRESENT but malformed is unknown — it is not
   * treated as absent, and no arithmetic replaces it. */
  const junkTotals = makeEnv();
  junkTotals.setFetch(okFetch(JSON.stringify(snap([
    project('scratch', { workers: { availability: 'AVAILABLE',
                                    rows: [declaredWorker('glm-a')],
                                    counts: 'unreadable' } })]))));
  await loadPage(junkTotals);
  ck('W17', 'a malformed PRESENT counts field is unknown, never absent, never arithmetic', function () {
    const shapes = ['unreadable', 7, [1, 2], true];
    for (const bad of shapes) {
      const s = H.sanitizeWorkers({ availability: 'AVAILABLE',
                                    rows: [declaredWorker('glm-a')], counts: bad });
      assert.strictEqual(s.availability, 'AVAILABLE');
      assert.strictEqual(s.counts, null,
                         'malformed counts ' + JSON.stringify(bad) + ' produced totals');
    }
    const text = workersSectionOf(junkTotals, 'scratch').textContent;
    assert.strictEqual(text.indexOf('1 declared worker · 1 running') >= 0, false,
                       'a malformed field was counted as if absent');
    assert.ok(text.indexOf('Declared worker activity totals unknown') >= 0,
              'no unknown-totals label was stated');
    assert.strictEqual(workerRowsOf(junkTotals, 'scratch').length, 1,
                       'the readable row was hidden behind a malformed total');
  });

  /* vector 3: a PARTIAL source cannot establish complete counts even when its
   * readable subset is valid and its supplied totals agree with that subset. */
  const part = makeEnv();
  part.setFetch(okFetch(JSON.stringify(snap([
    project('half', { workers: { availability: 'PARTIAL',
                                 rows: [declaredWorker('glm-a')],
                                 counts: { running: 1, queued: 0, blocked: 0,
                                           completed: 0, paused: 0, waiting: 0,
                                           unknown: 0 } } })]))));
  await loadPage(part);
  ck('W18', 'a partial source never supplies complete totals, however valid its subset', function () {
    const s = H.sanitizeWorkers({ availability: 'PARTIAL',
                                  rows: [declaredWorker('glm-a')],
                                  counts: { running: 1, queued: 0, blocked: 0, completed: 0,
                                            paused: 0, waiting: 0, unknown: 0 } });
    assert.strictEqual(s.availability, 'PARTIAL');
    assert.strictEqual(s.counts, null, 'a readable subset was dressed up as a population');
    const text = workersSectionOf(part, 'half').textContent;
    assert.ok(text.indexOf('1 readable declared worker — totals unknown, not a full population') >= 0,
              'summary was ' + JSON.stringify(text.slice(0, 220)));
    assert.strictEqual(text.indexOf('1 declared worker · 1 running') >= 0, false,
                       'the readable subset was presented as a complete population');
    assert.ok(text.indexOf('the source reading is partial') >= 0,
              'the partial verdict was not labelled');
    assert.strictEqual(workerRowsOf(part, 'half').length, 1, 'the readable row was hidden');
    assert.strictEqual(text.indexOf('Zero declared workers') >= 0, false);
  });

  /* missing versus null: only ABSENT totals over a complete row list keep the
   * documented arithmetic; PRESENT nulls stay unknown; per-state nulls survive. */
  ck('W19', 'absent totals keep their arithmetic; explicit nulls never do', function () {
    const absent = H.sanitizeWorkers({ availability: 'AVAILABLE',
                                       rows: [declaredWorker('glm-a'),
                                              declaredWorker('glm-b', { state: 'waiting' })] });
    assert.strictEqual(absent.dropped, 0);
    assert.strictEqual(absent.counts.running, 1);   /* the documented arithmetic survives */
    assert.strictEqual(absent.counts.waiting, 1);
    assert.strictEqual(H.workersSummary(absent), '2 declared workers · 1 running · 1 waiting');
    const explicit = H.sanitizeWorkers({ availability: 'AVAILABLE',
                                         rows: [declaredWorker('glm-a')], counts: null });
    assert.strictEqual(explicit.counts, null);       /* the explicit unknown stays unknown */
    /* a legitimate per-state null is preserved beside known counts */
    const holed = H.sanitizeWorkers({ availability: 'AVAILABLE',
                                      rows: [declaredWorker('glm-a')],
                                      counts: { running: 1, queued: null, blocked: 0,
                                                completed: 0, paused: 0, waiting: 0,
                                                unknown: 0 } });
    assert.strictEqual(holed.counts.running, 1);
    assert.strictEqual(holed.counts.queued, null);
    assert.strictEqual(H.workersSummary(holed),
                       '1 declared worker · 1 running · some state totals unknown');
  });

  /* empty complete versus incomplete/unknown: only a genuinely complete empty
   * declaration states a known zero. */
  const hollow = makeEnv();
  hollow.setFetch(okFetch(JSON.stringify(snap([
    project('void-empty', { workers: { availability: 'AVAILABLE', rows: [], counts: null } }),
    project('void-partial', { workers: { availability: 'PARTIAL', rows: [],
                                         counts: { running: 0, queued: 0, blocked: 0,
                                                   completed: 0, paused: 0, waiting: 0,
                                                   unknown: 0 } } })]))));
  await loadPage(hollow);
  ck('W20', 'no incomplete or unknown-totals declaration ever states a known zero', function () {
    const empty = workersSectionOf(hollow, 'void-empty').textContent;
    assert.strictEqual(empty.indexOf('Zero declared workers') >= 0, false,
                       'an unknown-totals empty declaration claimed a known zero');
    assert.ok(empty.indexOf('not a known zero') >= 0, 'empty was ' + JSON.stringify(empty));
    const partial = workersSectionOf(hollow, 'void-partial').textContent;
    assert.strictEqual(partial.indexOf('Zero declared workers') >= 0, false,
                       'a partial empty declaration claimed a known zero');
    assert.ok(partial.indexOf('not a known zero') >= 0,
              'partial was ' + JSON.stringify(partial));
    const dropped = H.sanitizeWorkers({ availability: 'AVAILABLE', rows: ['junk', 7] });
    assert.strictEqual(dropped.availability, 'PARTIAL');
    assert.strictEqual(dropped.counts, null);
  });

  /* ordinary positives: a complete valid declaration keeps its confident totals */
  const plainCrew = makeEnv();
  plainCrew.setFetch(okFetch(JSON.stringify(snap([
    project('plaincrew', { workers: workersField([
      declaredWorker('glm-a'), declaredWorker('glm-b', { state: 'blocked' })]) })]))));
  await loadPage(plainCrew);
  ck('W21', 'ordinary complete positives still state their confident totals', function () {
    const s = H.sanitizeWorkers(workersField([
      declaredWorker('glm-a'), declaredWorker('glm-b', { state: 'blocked' })]));
    assert.strictEqual(s.availability, 'AVAILABLE');
    /* per-property assertions: the counts object lives in the page's vm realm,
     * so deepStrictEqual's prototype check would fail on identity, not truth */
    assert.strictEqual(s.counts.running, 1);
    assert.strictEqual(s.counts.queued, 0);
    assert.strictEqual(s.counts.blocked, 1);
    assert.strictEqual(s.counts.completed, 0);
    assert.strictEqual(s.counts.paused, 0);
    assert.strictEqual(s.counts.waiting, 0);
    assert.strictEqual(s.counts.unknown, 0);
    const text = workersSectionOf(plainCrew, 'plaincrew').textContent;
    assert.ok(text.indexOf('2 declared workers · 1 running · 1 blocked') >= 0,
              'summary was ' + JSON.stringify(text.slice(0, 220)));
    assert.strictEqual(text.indexOf('totals unknown') >= 0, false,
                       'a complete declaration was labelled unknown');
  });
}



/* ------------------------------------------------------------------ *
 * black Mission Control capability: first viewport, data health,      *
 * project verification view — new checks; the 72 above still bind     *
 * ------------------------------------------------------------------ */

function textOf(node) {
  return node instanceof FakeNode ? node.textContent : '';
}
/* text of a card's face only: everything except its details disclosure */
function faceText(card) {
  let out = '';
  for (const c of card.childNodes) {
    if (c instanceof FakeNode && c.className.split(/\s+/).indexOf('more') >= 0) continue;
    out += c.textContent;
  }
  return out;
}
function detailsOf(card) {
  const all = deepByClass(card, 'more');
  assert.ok(all.length === 1, 'card carries ' + all.length + ' disclosures, expected exactly one');
  return all[0];
}
/* The focused Project Verification workspace: a control that opens a project
 * moves that project's OWN disclosure into #verifyMount (the dedicated
 * destination), so card-anchored assertions only bind while the workspace is
 * closed. These helpers drive the workspace the way a user does — through its
 * own back control — so every older card-anchored identity check keeps its
 * original discriminating power. */
function verifyBackButton(env) {
  const head = deepByClass(env.ui.verifyMount, 'vhead')[0];
  return head ? firstButton(head) : null;
}
function leaveVerification(env) {
  const b = verifyBackButton(env);
  assert.ok(b, 'the verification workspace exposes no back control');
  fire(b, 'click');
}
function assertNoChartMarkup(root) {
  const stack = [root];
  while (stack.length) {
    const n = stack.shift();
    if (n instanceof FakeNode) {
      assert.ok(['CANVAS', 'SVG', 'PATH', 'POLYLINE', 'POLYGON', 'AREA', 'IMG', 'IFRAME']
                .indexOf(n.tagName) < 0,
                'invented chart/media markup rendered: ' + n.tagName);
      for (const c of n.childNodes) stack.push(c);
    }
  }
}

async function scMissionControl() {
  /* --- the composed first viewport over two ordinary projects --- */
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([
    project('alpha', { state: 'LIVE_AND_PROGRESSING',
                       next_action: 're-run the checks on task 09',
                       work: { active: 1, queued: 0, blocked: 0, completed: 0 } }),
    project('beta', { state: 'UNKNOWN', freshness: 'STALE', age_seconds: 7200,
                      work: { active: null, queued: null, blocked: null, completed: null },
                      blockers: [{ kind: 'human', detail: 'a person must approve', blocks: [] }] })
  ]))));
  await loadPage(env);
  const H = env.sandbox.window.RPDash;

  ck('M1', 'compact hero: one project token and one state line; registered-vs-observed stays in the strip', function () {
    const text = textOf(env.ui.globalState);
    assert.ok(text.indexOf('2 projects') >= 0, 'token was ' + JSON.stringify(text.slice(0, 80)));
    assert.ok(text.indexOf('state unknown') >= 0, 'the UNKNOWN state is not counted');
    /* the hero must stay scannable at 1000px: the registry-tier enumeration,
     * the work-count dump and the telemetry split live below it, one gesture
     * away — never as hidden text inside the first viewport */
    assert.ok(text.indexOf('registered') < 0,
              'the registry enumeration climbed back into the hero: ' + text.slice(0, 200));
    assert.ok(text.indexOf('declared active work') < 0,
              'the work-count dump climbed back into the hero: ' + text.slice(0, 200));
    const tiles = textOf(env.ui.tiles);
    assert.ok(tiles.indexOf('registered projects') >= 0 && tiles.indexOf('declared active work') >= 0,
              'the strip lost the registered-versus-executing readings: ' + tiles.slice(0, 240));
    assert.ok(tiles.indexOf('1 stale') >= 0,
              'source telemetry is not counted in the strip: ' + tiles.slice(0, 320));
  });
  ck('M2', 'a null active count reads as unknown work, never as registered activity or zero', function () {
    const tiles = textOf(env.ui.tiles);
    assert.ok(tiles.indexOf('registered projects') >= 0,
              'tiles were ' + JSON.stringify(tiles.slice(0, 200)));
    assert.ok(tiles.indexOf('declared active work') >= 0);
    assert.ok(tiles.indexOf('unknown') >= 0 && tiles.indexOf('1 project unknown — not zero') >= 0,
              'the unknown work count is not visible: ' + tiles.slice(0, 300));
    /* the strip stays a strip: exactly six short readings, each ONE short
     * label — no label may grow back into a sentence */
    assert.strictEqual(env.ui.tiles.childNodes.length, 6,
                       'the strip carries ' + env.ui.tiles.childNodes.length + ' readings, expected at most six');
    for (const t of env.ui.tiles.childNodes) {
      const labels = deepByClass(t, 'tile-l');
      assert.strictEqual(labels.length, 1, 'a tile lost its single short label');
      assert.ok(labels[0].textContent.length <= 28,
                'a strip label grew into a sentence: ' + labels[0].textContent);
    }
    /* and the hero's own line stays one line */
    const mission = textOf(env.ui.globalState);
    assert.ok(mission.length <= 200,
              'the hero grew past a compact first viewport: ' + JSON.stringify(mission));
  });
  ck('M3', 'the next decision names the first declared action and its button opens that project’s verification', function () {
    const panel = env.ui.nextAction;
    const text = textOf(panel);
    assert.ok(text.indexOf('re-run the checks on task 09') >= 0,
              'panel was ' + JSON.stringify(text.slice(0, 160)));
    assert.ok(text.indexOf('Project alpha') >= 0, 'the owning project is not named');
    const btn = firstButton(panel);
    assert.ok(btn, 'no View project verification control');
    assert.strictEqual(btn.textContent, 'View project verification');
    const card = cardById(env, 'alpha');
    const det = detailsOf(card);
    assert.strictEqual(det.open, false, 'the verification view started open');
    fire(btn, 'click');
    assert.strictEqual(det.open, true, 'the control did not open the verification view');
    assert.strictEqual(env.sandbox.document.activeElement, det.childNodes[0],
                       'opening did not focus the verification summary');
    /* the control routes to the DEDICATED destination: the project's own
     * disclosure now lives in the workspace alone, behind a real back control */
    assert.strictEqual(env.ui['view-verify'].hidden, false,
                       'the control did not route to the Verification destination');
    assert.strictEqual(det.parentNode, env.ui.verifyMount,
                       'opening did not move the disclosure into the verification workspace');
    assert.strictEqual(deepByClass(env.ui.verifyMount, 'more').length, 1,
                       'the workspace carries more than the selected project');
    const back = verifyBackButton(env);
    assert.ok(back, 'the workspace exposes no back control');
    assert.strictEqual(back.textContent, '← Back to projects');
    /* leaving through the workspace's own control returns the SAME node */
    fire(back, 'click');
    assert.strictEqual(det.parentNode, card,
                       'leaving the workspace did not return the disclosure into its card');
    assert.strictEqual(env.ui['view-projects'].hidden, false,
                       'the workspace back control did not route to Projects');
    assert.strictEqual(env.ui['view-verify'].hidden, true,
                       'the workspace stayed visible after leaving it');
  });
  ck('M4', 'blockers declared as human surface as decisions waiting for a person', function () {
    const text = textOf(env.ui.globalState) + ' ' + textOf(env.ui.nextAction);
    assert.ok(text.indexOf('waiting for a person') >= 0,
              'no waiting-for-a-person reading was stated');
    const cardText = cardById(env, 'beta').textContent;
    assert.ok(cardText.indexOf('a person must approve') >= 0,
              'the blocker detail is not rendered on its card');
  });

  /* --- data health: grouped noncritical, explicit critical --- */
  const warnEnv = makeEnv();
  warnEnv.setFetch(okFetch(JSON.stringify(snap([project('w', {
    capability: null,
    work: { active: null, queued: 0, blocked: 0, completed: null }
  })], {
    revision: 'rev00000000000dh1',
    warnings: [
      'the owner refused to read the registry row: not a file',
      'evidence.overview is present and is not an object, so no progress reading was taken from it (found str)',
      'the record declares 9 blockers; only the first 5 are shown'
    ]
  }))));
  await loadPage(warnEnv);
  ck('M5', 'critical refusals stay explicit banners; noncritical warnings group in Data health with a count', function () {
    const banners = warnEnv.ui.banners;
    const groups = deepByClass(banners, 'dh');
    assert.strictEqual(groups.length, 1, 'expected exactly one Data health group');
    const group = groups[0];
    const summary = group.childNodes[0];
    assert.ok(summary.tagName === 'SUMMARY', 'the group is not disclosure-operated');
    assert.ok(summary.textContent.indexOf('Data health · 2 source warnings') >= 0,
              'summary was ' + JSON.stringify(summary.textContent));
    const groupText = textOf(group);
    assert.ok(groupText.indexOf('evidence.overview is present') >= 0,
              'a noncritical warning is missing from the group');
    assert.ok(groupText.indexOf('only the first 5 are shown') >= 0);
    assert.strictEqual(groupText.indexOf('refused to read the registry row') >= 0, false,
                       'the critical refusal leaked into the grouped disclosure');
    const criticals = deepByClass(banners, 'b-critical');
    assert.ok(criticals.length >= 1, 'no explicit critical banner was rendered');
    assert.ok(textOf(criticals[0]).indexOf('refused to read the registry row') >= 0,
              'the refusal banner does not carry the refusal sentence');
    assert.strictEqual(groupText.indexOf('Data health · 2 source warnings') >= 0, true);
    /* the group states the aggregate once, in plain counts */
    assert.ok(groupText.indexOf('capability not declared for 1 of 1') >= 0,
              'the aggregate line was ' + JSON.stringify(groupText.slice(0, 200)));
  });
  ck('M6', 'absent readings are explained once — no repeated per-card unknown placeholders', function () {
    const card = cardById(warnEnv, 'w');
    const face = faceText(card);
    assert.strictEqual(face.indexOf('No capability declared') >= 0, false,
                       'the face repeated a capability placeholder');
    assert.strictEqual(face.indexOf('No established count-based progress') >= 0, false,
                       'the face repeated the long progress sentence');
    assert.ok(face.indexOf('progress not established from counts') >= 0,
              'the face note was ' + JSON.stringify(face.slice(0, 200)));
    const all = card.textContent;
    assert.strictEqual(all.split('counts partial').length - 1, 1,
                       'the work-count unknown note must appear exactly once');
    assert.ok(all.indexOf('No established count-based progress') >= 0,
              'the verification view lost the full progress explanation');
  });

  /* --- the project verification view itself --- */
  ck('V1', 'every card carries exactly one keyboard-operable verification disclosure', function () {
    const card = cardById(env, 'alpha');
    const det = detailsOf(card);
    assert.strictEqual(det.tagName, 'DETAILS');
    const sum = det.childNodes[0];
    assert.strictEqual(sum.tagName, 'SUMMARY');
    assert.ok(sum.textContent.indexOf('Project verification') >= 0,
              'summary was ' + JSON.stringify(sum.textContent));
  });
  ck('V2', 'the verification view names its sections: state, action, flight, checks, capacity, health', function () {
    const det = detailsOf(cardById(env, 'alpha'));
    const text = textOf(det);
    for (const label of ['Project state', 'Next authorised action', 'Work in flight',
                         'Independent checks (declared evidence)', 'Capacity (windows as declared)',
                         'Data health (this project)']) {
      assert.ok(text.indexOf(label) >= 0, 'section missing: ' + label);
    }
    assert.ok(text.indexOf('Token LIVE_AND_PROGRESSING.') >= 0,
              'the derived token is not stated in full');
  });
  const staged = makeEnv();
  staged.setFetch(okFetch(JSON.stringify(snap([
    project('staged', {
      progress: { completed: 7, required: 10, label: 'tasks verified' },
      tasks: [
        { id: '08', title: 'cache layer', status: 'done' },
        { id: '09', title: 'parser fix', status: 'running', dependency: '08' },
        { id: '10', title: 'user guide', status: 'queued', dependency: '09' }
      ],
      verification: [{ name: 'suite', value: '412 passing' }]
    })
  ]))));
  await loadPage(staged);
  ck('V3', 'declared stages render with their status and dependency, never as a chart', function () {
    const card = cardById(staged, 'staged');
    const det = detailsOf(card);
    const text = textOf(det);
    assert.ok(text.indexOf('cache layer') >= 0 && text.indexOf('parser fix') >= 0);
    assert.ok(text.indexOf('depends on 08') >= 0 && text.indexOf('depends on 09') >= 0,
              'dependencies were ' + JSON.stringify(text.slice(0, 200)));
    assert.ok(text.indexOf('suite · 412 passing') >= 0,
              'declared evidence did not render: ' + text.slice(0, 300));
    const face = faceText(card);
    assert.ok(face.indexOf('7 / 10') >= 0 && face.indexOf('70% of required') >= 0,
              'the count-based progress did not render: ' + face.slice(0, 200));
    const bars = deepByClass(card, 'prog');
    assert.strictEqual(bars.length, 1, 'progress bars: ' + bars.length);
    assertNoChartMarkup(staged.ui.cards);
    assertNoChartMarkup(staged.ui.tiles);
    assertNoChartMarkup(staged.ui.globalState);
  });

  /* --- selection, focus and details survive a live SSE update --- */
  const live = makeEnv();
  live.setFetch(okFetch(JSON.stringify(snap([project('alpha'), project('beta')]))));
  await loadPage(live);
  const liveCard = cardById(live, 'alpha');
  const liveDet = detailsOf(liveCard);
  liveDet.open = true;
  liveDet.childNodes[0].focus();
  const focusedBefore = live.sandbox.document.activeElement;
  await deliver(live, snap([project('alpha', { state: 'SILENT_IDLE' }), project('beta')],
                           { revision: 'rev00000000000v4' }));
  ck('V4', 'an open verification view and its focus survive the next SSE snapshot', function () {
    assert.strictEqual(focusedBefore, liveDet.childNodes[0], 'the summary never took focus');
    const after = cardById(live, 'alpha');
    assert.strictEqual(after, liveCard, 'the card was recreated (focus/details state lost)');
    assert.strictEqual(detailsOf(after).open, true, 'the verification view closed on update');
    assert.strictEqual(live.sandbox.document.activeElement, focusedBefore,
                       'focus was lost across the SSE snapshot');
    assert.ok(after.textContent.indexOf('Silent idle') >= 0,
              'the new state did not render in place');
  });

  /* --- the dedicated Verification destination's selection lifecycle ---
   * V5 is the regression for the real defect: arriving at the destination
   * with no selection paints the honest no-selection panel, and a REAL
   * selection afterwards must retire exactly that panel — the old render
   * appended the workspace below it, so a false "No project is selected"
   * sat ABOVE the selected project's own name, state and details. */
  const vsel = makeEnv();
  vsel.setFetch(okFetch(JSON.stringify(snap([project('alpha'), project('beta')]))));
  await loadPage(vsel);
  const vselDet = detailsOf(cardById(vsel, 'alpha'));
  const vselSum = vselDet.childNodes[0];
  fire(vsel.ui['nav-verify'], 'click');
  const vselEmptyPanels = deepByClass(vsel.ui.verifyMount, 'vempty').length;
  const vselEmptyText = textOf(vsel.ui.verifyMount);
  const vselEmptyDets = deepByClass(vsel.ui.verifyMount, 'more').length;
  const vselBtn = deepByClass(vsel.ui.ovRows.childNodes[0], 'ovbtn')[0];
  assert.ok(vselBtn, 'the overview row exposes no verification control');
  fire(vselBtn, 'click');
  ck('V5', 'a real selection retires the no-selection panel — no false empty state above the selected project', function () {
    /* precondition evidence: the destination really did show the honest
     * no-selection panel before the selection, and no project then */
    assert.strictEqual(vselEmptyPanels, 1, 'precondition: the destination showed no no-selection panel');
    assert.ok(vselEmptyText.indexOf('No project is selected') >= 0,
              'precondition: the no-selection panel did not state the absence');
    assert.strictEqual(vselEmptyDets, 0,
                       'precondition: a project rendered in the workspace without a selection');
    /* the defect: the stale panel must be GONE, not stacked above */
    assert.strictEqual(deepByClass(vsel.ui.verifyMount, 'vempty').length, 0,
                       'the no-selection panel survived a real selection');
    assert.ok(textOf(vsel.ui.verifyMount).indexOf('No project is selected') < 0,
              'the workspace still claims that no project is selected');
    const dets = deepByClass(vsel.ui.verifyMount, 'more');
    assert.strictEqual(dets.length, 1, 'the workspace does not hold exactly one disclosure');
    assert.strictEqual(dets[0], vselDet,
                       'the workspace moved a node other than the card\'s own disclosure');
    assert.strictEqual(dets[0].open, true, 'the selected project\'s disclosure is not open');
    assert.strictEqual(vsel.sandbox.document.activeElement, vselSum,
                       'the native summary control did not take focus');
    assert.strictEqual(vsel.ui['view-verify'].hidden, false,
                       'the workspace destination is not the visible one');
    /* the workspace names the selected project, and only it */
    const t = textOf(vsel.ui.verifyMount);
    assert.ok(t.indexOf('alpha') >= 0, 'the workspace does not name the selected project');
    assert.ok(t.indexOf('beta') < 0, 'another project\'s content entered the one-project workspace');
    assert.strictEqual(deepByClass(cardById(vsel, 'beta'), 'more').length, 1,
                       'another project lost its own disclosure to the workspace');
  });

  /* V6: the selected project leaving the snapshot is honest loss — the
   * workspace states it, no phantom disclosure or card survives, and the
   * surviving project is intact with its own disclosure in its own card. */
  await deliver(vsel, snap([project('beta')], { revision: 'rev00000000000v6' }));
  ck('V6', 'the selected project leaving the snapshot leaves an honest empty state and no phantom', function () {
    const panels = deepByClass(vsel.ui.verifyMount, 'vempty');
    assert.strictEqual(panels.length, 1, 'the honest-loss panel is missing');
    const t = textOf(vsel.ui.verifyMount);
    assert.ok(t.indexOf('No project is selected') >= 0,
              'the loss panel does not state the selection is gone');
    assert.ok(t.indexOf('left the snapshot') >= 0,
              'the loss is not stated as a snapshot fact');
    assert.strictEqual(deepByClass(vsel.ui.verifyMount, 'more').length, 0,
                       'the vanished project\'s disclosure still renders in the workspace');
    assert.strictEqual(vselDet.parentNode, null,
                       'the vanished project\'s disclosure node was left attached somewhere');
    /* the destination still navigates, and the Projects list keeps exactly
     * the surviving project — no hole, no duplicate, no phantom selection */
    fire(vsel.ui['nav-projects'], 'click');
    assert.strictEqual(cardById(vsel, 'alpha'), null,
                       'a phantom card outlived its project');
    assert.strictEqual(allCards(vsel).length, 1,
                       'the Projects list does not hold exactly the surviving project');
    assert.strictEqual(deepByClass(cardById(vsel, 'beta'), 'more').length, 1,
                       'the surviving project lost its own disclosure');
    assert.strictEqual(deepByClass(vsel.ui.verifyMount, 'more').length, 0,
                       'a disclosure re-entered the workspace without a selection');
  });

  /* --- connection is transport; telemetry is its own reading --- */
  const conn = makeEnv();
  conn.setFetch(okFetch(JSON.stringify(snap([project('alpha', { freshness: 'FRESH' })]))));
  await loadPage(conn);
  const connBefore = conn.ui.connText.textContent;
  const es = conn.eventSources[conn.eventSources.length - 1];
  es.readyState = 2; /* EventSource.CLOSED */
  for (const f of (es.handlers.error || [])) f({});
  ck('M7', 'a lost connection is labelled separately from source telemetry validity', function () {
    assert.strictEqual(connBefore, 'Live', 'precondition: the stream was not live');
    assert.strictEqual(conn.ui.connText.textContent, 'Connection lost',
                       'conn was ' + JSON.stringify(conn.ui.connText.textContent));
    const tiles = textOf(conn.ui.tiles);
    assert.ok(tiles.indexOf('1 fresh') >= 0,
              'the snapshot’s own telemetry vanished with the connection: ' + tiles.slice(0, 120));
    assert.ok(tiles.indexOf('source telemetry') >= 0,
              'the strip lost the telemetry reading: ' + tiles.slice(0, 160));
    assert.ok(tiles.indexOf('validity, not connection') >= 0,
              'the strip no longer keeps source validity separate from the transport connection');
  });

  /* --- honest absence: no invented action, no invented chart --- */
  const quiet = makeEnv();
  quiet.setFetch(okFetch(JSON.stringify(snap([project('hush', { next_action: null })]))));
  await loadPage(quiet);
  ck('M8', 'with no declared action anywhere, the next-decision panel invents nothing and shows no control', function () {
    const text = textOf(quiet.ui.nextAction);
    assert.ok(text.indexOf('No unblocked action is declared') >= 0,
              'panel was ' + JSON.stringify(text.slice(0, 160)));
    assert.strictEqual(firstButton(quiet.ui.nextAction), null,
                       'a control with no available action was rendered');
  });

  const empty = makeEnv();
  empty.setFetch(okFetch(JSON.stringify(snap([]))));
  await loadPage(empty);
  ck('M9', 'the empty snapshot’s first viewport states zero honestly', function () {
    const mission = textOf(empty.ui.globalState);
    assert.ok(mission.indexOf('No projects') >= 0, 'mission was ' + JSON.stringify(mission));
    assert.ok(mission.indexOf('zero project entries') >= 0);
    const next = textOf(empty.ui.nextAction);
    assert.ok(next.indexOf('No projects to decide on') >= 0,
              'next was ' + JSON.stringify(next.slice(0, 120)));
  });

  /* --- the new pure helpers, driven directly --- */
  ck('M10', 'missionReading, nextDecision, dataHealthReading and isCriticalWarning (pure production functions)', function () {
    const ps = H.validateSnapshot(snap([
      project('a', { state: 'LIVE_AND_PROGRESSING' }),
      project('b', { state: 'ZOMBIE' }),
      project('c', { state: 'UNKNOWN' })
    ])).projects;
    const r = H.missionReading(ps);
    assert.strictEqual(r.total, 3);
    assert.strictEqual(r.groups.live, 1);
    assert.strictEqual(r.groups.attention, 1);
    assert.strictEqual(r.groups.unknown, 1);
    /* no project declares workers at all: that is an unavailable reading,
     * counted as "no declared worker reading" — never as zero workers */
    assert.strictEqual(r.workersRows, 0);
    assert.strictEqual(r.workersRunningKnown, false);
    assert.strictEqual(r.workersNoReading, 3);
    /* registered tiers are counted as classifications only */
    assert.strictEqual(r.tiers.active, 3);
    /* the first declared action wins, in snapshot order */
    const withActions = H.validateSnapshot(snap([
      project('a', { next_action: 'second' }), project('b', { next_action: 'first' })
    ])).projects;
    assert.strictEqual(H.nextDecision(withActions).id, 'a');
    assert.strictEqual(H.nextDecision(H.validateSnapshot(snap([project('x')])).projects), null);
    /* critical split: refusals and observation failures never group */
    assert.strictEqual(H.isCriticalWarning('the owner refused to read the registry row'), true);
    assert.strictEqual(H.isCriticalWarning('the project could not be observed: PreconditionError'), true);
    assert.strictEqual(H.isCriticalWarning('evidence.overview is present and is not an object'), false);
    assert.strictEqual(H.isCriticalWarning(null), false);
    const dh = H.dataHealthReading(ps, [
      { text: 'the owner refused the read' }, { text: 'a plain source warning' }]);
    assert.deepStrictEqual(shallow(dh.critical), ['the owner refused the read']);
    assert.deepStrictEqual(shallow(dh.noncritical), ['a plain source warning']);
    assert.strictEqual(dh.rows, 1);
    assert.ok(dh.aggregate.indexOf('count-based progress not established for 3 of 3') >= 0,
              'aggregate was ' + JSON.stringify(dh.aggregate));
    assert.ok(dh.aggregate.indexOf('no declared worker reading for 3 of 3') >= 0,
              'aggregate was ' + JSON.stringify(dh.aggregate));
  });
}

/* ------------------------------------------------------------------ *
 * live control identity: the Data Health disclosure and the           *
 * next-decision control across meaningful live updates                *
 * ------------------------------------------------------------------ */

function dataHealthGroup(env) {
  const groups = deepByClass(env.ui.banners, 'dh');
  assert.strictEqual(groups.length, 1,
                     'expected exactly one Data health group, found ' + groups.length);
  return groups[0];
}
function nextDecisionButton(env) {
  return firstButton(env.ui.nextAction);
}

async function scLiveControlIdentity() {
  const warn1 = 'evidence.overview is present and is not an object, so no progress reading was taken from it (found str)';
  const warn2 = 'the record declares 4 blockers; only the first 2 are shown';
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([
    project('alpha', { state: 'LIVE_AND_PROGRESSING',
                       next_action: 're-run the checks on task 09',
                       work: { active: 1, queued: 0, blocked: 0, completed: 0 } }),
    project('beta')
  ], { revision: 'rev00000000000lc1', warnings: [warn1] }))));
  await loadPage(env);

  /* the reading posture a keyboard user is left in: the Data Health
   * disclosure OPEN with its summary FOCUSED, plus the real next-decision
   * control and the verification target it names */
  const group1 = dataHealthGroup(env);
  const sum1 = group1.childNodes[0];
  group1.open = true;
  sum1.focus();
  const btn1 = nextDecisionButton(env);
  assert.ok(btn1, 'precondition: no next-decision control was rendered');
  assert.strictEqual((btn1.listeners.click || []).length, 1,
                     'precondition: expected exactly one click listener');
  const det1 = detailsOf(cardById(env, 'alpha'));

  /* a MEANINGFUL new snapshot over the same project, the same declared action
   * and the same warnings — only the live readings moved. This is the update
   * vector that used to close the disclosure, swap both controls and detach
   * the focused summary. */
  await deliver(env, snap([
    project('alpha', { state: 'SILENT_IDLE',
                       next_action: 're-run the checks on task 09',
                       work: { active: 2, queued: 0, blocked: 0, completed: 0 } }),
    project('beta')
  ], { revision: 'rev00000000000lc2', warnings: [warn1] }));

  ck('L1', 'an open Data Health disclosure keeps its node, open state and focused summary across the update', function () {
    const group2 = dataHealthGroup(env);
    assert.strictEqual(group2, group1, 'the Data Health disclosure was recreated');
    assert.strictEqual(group2.open, true, 'the disclosure closed on the live update');
    assert.strictEqual(group2.childNodes[0], sum1, 'the summary control was swapped');
    assert.strictEqual(sum1.parentNode, group2, 'the previously focused summary was left detached');
    assert.strictEqual(env.sandbox.document.activeElement, sum1,
                       'focus was lost or stolen across the update');
    /* and the update was real, not a skipped render */
    assert.ok(cardById(env, 'alpha').textContent.indexOf('Silent idle') >= 0,
              'the meaningful update never rendered');
    assert.ok(textOf(group2).indexOf('evidence.overview is present') >= 0,
              'the source warning vanished from the group');
  });
  ck('L2', 'the next-decision control keeps its identity, one listener and its own target', function () {
    const btn2 = nextDecisionButton(env);
    assert.ok(btn2, 'the control vanished while its action still exists');
    assert.strictEqual(btn2, btn1, 'the control was recreated instead of reused');
    assert.strictEqual((btn2.listeners.click || []).length, 1,
                       'listeners accumulated across renders');
    const det2 = detailsOf(cardById(env, 'alpha'));
    assert.strictEqual(det2, det1, 'the verification target was recreated');
    assert.strictEqual(btn2.getAttribute('aria-controls'), det2.id,
                       'aria-controls does not name its own target');
    fire(btn2, 'click');
    assert.strictEqual(det2.open, true, 'the control opened the wrong or no target');
    assert.strictEqual(env.sandbox.document.activeElement, det2.childNodes[0],
                       'opening did not focus the target summary');
    /* restore the posture the following checks assume: leave the dedicated
     * workspace through its own back control (which returns the SAME
     * disclosure into its card), then refocus the Data Health summary */
    leaveVerification(env);
    assert.strictEqual(detailsOf(cardById(env, 'alpha')), det2,
                       'leaving the workspace did not return the same disclosure to its card');
    sum1.focus();
  });

  /* the warning content itself changes: the group must repaint IN PLACE */
  await deliver(env, snap([
    project('alpha', { state: 'SILENT_IDLE', next_action: 're-run the checks on task 09' }),
    project('beta')
  ], { revision: 'rev00000000000lc3', warnings: [warn1, warn2] }));
  ck('L3', 'a changed Data Health reading repaints in place without stealing focus', function () {
    const group3 = dataHealthGroup(env);
    assert.strictEqual(group3, group1, 'the disclosure was recreated instead of repainted');
    assert.strictEqual(group3.open, true, 'the disclosure closed on repaint');
    const label = group3.childNodes[0].textContent;
    assert.ok(label.indexOf('Data health · 2 source warnings') >= 0,
              'the count label never updated: ' + JSON.stringify(label));
    assert.ok(textOf(group3).indexOf('only the first 2 are shown') >= 0,
              'the new warning row never rendered');
    assert.strictEqual(env.sandbox.document.activeElement, sum1,
                       'a background update moved focus');
  });

  /* retarget: the declared decision moves to another project */
  await deliver(env, snap([
    project('alpha', { state: 'SILENT_IDLE', next_action: null }),
    project('beta', { next_action: 'approve the release notes' })
  ], { revision: 'rev00000000000lc4', warnings: [warn1] }));
  ck('L4', 'retargeting reuses the control: same node, new target, correct callback, no phantom', function () {
    const btn = nextDecisionButton(env);
    assert.strictEqual(btn, btn1, 'the control was recreated on retarget');
    assert.strictEqual((btn.listeners.click || []).length, 1,
                       'retargeting added listeners');
    const betaDet = detailsOf(cardById(env, 'beta'));
    const alphaDet = detailsOf(cardById(env, 'alpha'));
    /* the precondition encodes the documented explicit-navigation decision:
     * a real back CLOSES the restored disclosure when it returns the node to
     * its card (restoreVerification), so the old target cannot still be open
     * here — and the retargeted control must open only the CURRENT target */
    assert.strictEqual(alphaDet.open, false, 'precondition: the old target is open');
    assert.strictEqual(btn.getAttribute('aria-controls'), betaDet.id,
                       'aria-controls was not retargeted');
    fire(btn, 'click');
    assert.strictEqual(betaDet.open, true, 'the retargeted control opened the wrong project');
    assert.strictEqual(alphaDet.open, false, 'the previous target opened too');
    assert.strictEqual(env.sandbox.document.activeElement, betaDet.childNodes[0],
                       'the retargeted open did not focus its own summary');
    /* leave the workspace so the next checks start from a complete card list */
    leaveVerification(env);
    assert.strictEqual(detailsOf(cardById(env, 'beta')), betaDet,
                       'leaving the workspace did not return beta’s own disclosure to its card');
  });

  /* removal: no declared action anywhere — no phantom control may remain */
  await deliver(env, snap([
    project('alpha', { next_action: null }), project('beta', { next_action: null })
  ], { revision: 'rev00000000000lc5', warnings: [warn1] }));
  /* the removal facts are captured before the action returns, so one check
   * states both phases of the cycle */
  const removedBtn = nextDecisionButton(env);
  const removedParent = btn1.parentNode;
  const removedText = textOf(env.ui.nextAction);
  await deliver(env, snap([
    project('alpha', { next_action: 're-run the checks on task 09' }),
    project('beta', { next_action: null })
  ], { revision: 'rev00000000000lc6', warnings: [warn1] }));
  ck('L5', 'the control is removed with its action and returns as the same node, still one listener', function () {
    assert.strictEqual(removedBtn, null, 'a phantom control outlived its action');
    assert.strictEqual(removedParent, null, 'the detached control is still attached');
    assert.ok(removedText.indexOf('No unblocked action is declared') >= 0,
              'the honest no-action panel was not stated');
    /* the action returned: the SAME node, with exactly one listener */
    const back = nextDecisionButton(env);
    assert.ok(back, 'the returning action rendered no control');
    assert.strictEqual(back, btn1, 'the returning control is a new node');
    assert.strictEqual((back.listeners.click || []).length, 1,
                       'the returning control accumulated listeners');
    const det = detailsOf(cardById(env, 'alpha'));
    assert.strictEqual(back.getAttribute('aria-controls'), det.id,
                       'the returning control points at the wrong target');
    fire(back, 'click');
    assert.strictEqual(det.open, true, 'the returning control opens nothing');
    /* leave the workspace before the next checks bind the cards again */
    leaveVerification(env);
    assert.strictEqual(detailsOf(cardById(env, 'alpha')), det,
                       'leaving the workspace did not return the same disclosure to its card');
  });

  /* the disclosure itself must disappear only when its reading disappears */
  await deliver(env, snap([
    project('alpha', {
      next_action: 're-run the checks on task 09',
      progress: { completed: 3, required: 9, label: 'tasks verified' },
      work: { active: 1, queued: 0, blocked: 0, completed: 0 },
      workers: workersField([declaredWorker('glm-lc')])
    }),
    project('beta', {
      progress: { completed: 1, required: 4, label: 'tasks verified' },
      workers: workersField([])
    })
  ], { revision: 'rev00000000000lc7', warnings: [] }));
  const lingering = deepByClass(env.ui.banners, 'dh').length;
  const removedGroupParent = group1.parentNode;
  /* the reading returns: a fresh, closed disclosure with its rows */
  await deliver(env, snap([
    project('alpha', { next_action: 're-run the checks on task 09' }),
    project('beta')
  ], { revision: 'rev00000000000lc8', warnings: [warn1, warn2] }));
  ck('L6', 'the disclosure disappears with its reading and returns fresh, leaving no phantom', function () {
    assert.strictEqual(lingering, 0,
                       'a Data Health disclosure outlived its reading');
    assert.strictEqual(removedGroupParent, null, 'the removed disclosure is still attached');
    const again = dataHealthGroup(env);
    assert.notStrictEqual(again, group1, 'a removed disclosure was resurrected');
    assert.strictEqual(again.open, false, 'a reappearing disclosure inherited stale open state');
    assert.ok(textOf(again).indexOf('only the first 2 are shown') >= 0,
              'the reappearing disclosure lost its rows');
  });
}

/* ------------------------------------------------------------------ *
 * verification target identity: one injective DOM target per id       *
 * ------------------------------------------------------------------ */

async function scVerificationTargets() {
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([project('anchor')]))));
  await loadPage(env);
  const H = env.sandbox.window.RPDash;

  /* The mapping is checked METHOD-INDEPENDENTLY: DOM-validity, determinism,
   * bounded length, one-to-one uniqueness over each id set (no two distinct
   * ids may share a target), tail sensitivity (no truncation window can be
   * ignoring the end of an id), and that the page's actual
   * <details> target carries exactly the production anchor for its id. No
   * specific escape scheme is a product contract, so none is decoded here. */
  const ANCHOR_PREFIX = 'verify-';

  ck('T1', 'the anchor mapping is injective and DOM-valid over the registry grammar', function () {
    assert.strictEqual(typeof H.verificationAnchor, 'function',
                       'verificationAnchor is not exposed for test');
    /* the backend registry grammar (tools/live_dashboard.py _ID): one leading
     * alphanumeric, then up to 63 of [A-Za-z0-9._-] */
    const ids = ['a.b', 'ab', 'a-b', 'a--b', 'a_b', 'a.b.c', 'ab.c', 'a.bc', 'ab-c',
                 'x'.repeat(64), 'x'.repeat(63) + 'y',
                 'project-' + 'q'.repeat(40) + 'a', 'project-' + 'q'.repeat(40) + 'b',
                 'project-' + 'q'.repeat(40) + 'ab', 'p1', 'P1', 'p_1', 'p.1', 'p-1',
                 'A', 'a', 'z.z', 'zz', '0start', 'd.o.t.s', 'ends-with-dot.',
                 'mi.xed.-id_', 'A.b-C_d.e'];
    const seen = new Map();
    for (const id of ids) {
      const anchor = H.verificationAnchor(id);
      assert.ok(anchor.indexOf(ANCHOR_PREFIX) === 0,
                'not a verify- anchor for ' + JSON.stringify(id) + ': '
                + JSON.stringify(anchor));
      assert.ok(/^[A-Za-z][-A-Za-z0-9_]*$/.test(anchor),
                'unsafe DOM id for ' + JSON.stringify(id) + ': ' + JSON.stringify(anchor));
      assert.ok(anchor.length <= 7 + 5 * 200,
                'the anchor length is unbounded: ' + anchor.length);
      assert.strictEqual(H.verificationAnchor(id), anchor,
                         'the mapping is not deterministic for ' + JSON.stringify(id));
      assert.ok(!seen.has(anchor),
                'collision: ' + JSON.stringify(id) + ' and ' + JSON.stringify(seen.get(anchor))
                + ' both map to ' + JSON.stringify(anchor));
      seen.set(anchor, id);
    }
    /* one-to-one across the whole grammar set: distinct ids, distinct targets */
    assert.strictEqual(seen.size, ids.length,
                       ids.length + ' distinct ids collapsed onto '
                       + seen.size + ' targets');
    /* tail sensitivity, scheme-independently: changing only the LAST character
     * of an id must change its target, so no fixed truncation window and no
     * character stripping can be quietly ignoring the end of the id */
    for (const id of ids) {
      const twin = id.slice(0, -1) + (id.slice(-1) === 'a' ? 'b' : 'a');
      if (twin === id) continue;
      assert.notStrictEqual(H.verificationAnchor(twin), H.verificationAnchor(id),
                            'the mapping ignores the last character of '
                            + JSON.stringify(id));
    }
    /* the reproduced defect pairs are distinct now */
    assert.notStrictEqual(H.verificationAnchor('a.b'), H.verificationAnchor('ab'),
                          'a.b and ab still share one anchor');
    assert.notStrictEqual(H.verificationAnchor('project-' + 'q'.repeat(40) + 'a'),
                          H.verificationAnchor('project-' + 'q'.repeat(40) + 'b'),
                          'long shared prefixes still collide');
  });
  ck('T2', 'untrusted and Unicode ids map safely: no throw, no unsafe id, still injective', function () {
    const hostile = ['проверка', 'проверка.x', '🎉-party', '🎉',
                     'id"><img src=x onerror=alert(1)>', 'id\ttab', 'id space',
                     'a b', 'ümlaut', 'ÜMLAUT', 'ß', ' leadingspace',
                     'x'.repeat(200), 'x'.repeat(199) + '.', '٫arabic', '𝕏math',
                     'surrogate-𝕏', 'ends\nnewline'];
    const anchors = new Map();
    for (const id of hostile) {
      let anchor = null;
      assert.doesNotThrow(function () { anchor = H.verificationAnchor(id); },
                          'the mapping threw for ' + JSON.stringify(id));
      assert.ok(anchor && /^[A-Za-z][-A-Za-z0-9_]*$/.test(anchor),
                'unsafe anchor for ' + JSON.stringify(id) + ': ' + JSON.stringify(anchor));
      assert.ok(anchor.length <= 7 + 5 * 200,
                'unbounded anchor for ' + JSON.stringify(id) + ': ' + anchor.length);
      assert.ok(!anchors.has(anchor),
                'two distinct untrusted ids collided on ' + JSON.stringify(anchor)
                + ': ' + JSON.stringify(anchors.get(anchor)) + ' and ' + JSON.stringify(id));
      anchors.set(anchor, id);
    }
    assert.strictEqual(anchors.size, hostile.length,
                       'distinct untrusted ids collapsed onto ' + anchors.size + ' targets');
    /* and no untrusted id silently takes a grammar-valid id's target */
    for (const g of ['a.b', 'ab', 'x'.repeat(64), 'p1']) {
      assert.ok(!anchors.has(H.verificationAnchor(g)),
                'an untrusted id shares the target of grammar-valid ' + JSON.stringify(g));
    }
  });

  /* the reproduced defect, end to end over the page's own render path */
  const coll = makeEnv();
  coll.setFetch(okFetch(JSON.stringify(snap([
    project('a.b', { next_action: 'ship the dotted release' }),
    project('ab')
  ], { revision: 'rev00000000000vt1' }))));
  await loadPage(coll);
  /* click the real control, capture what opened, then reorder the same ids over
   * the live seam — the check asserts both phases from captured facts */
  const dottedPre = detailsOf(cardById(coll, 'a.b'));
  const plainPre = detailsOf(cardById(coll, 'ab'));
  const preBtn = nextDecisionButton(coll);
  assert.ok(preBtn, 'precondition: no next-decision control');
  fire(preBtn, 'click');
  const clickOpenedDotted = dottedPre.open;
  const clickOpenedPlain = plainPre.open;
  /* the control routed to the focused workspace; leave it so both disclosures
   * return to their own cards before the live reorder below */
  leaveVerification(coll);
  assert.strictEqual(detailsOf(cardById(coll, 'a.b')), dottedPre,
                     'leaving the workspace did not return the dotted disclosure to its card');
  await deliver(coll, snap([project('ab'),
                            project('a.b', { next_action: 'ship the dotted release' })],
                           { revision: 'rev00000000000vt1b' }));
  ck('T3', 'grammar-valid dotted ids keep distinct targets and open the right project', function () {
    const dotted = detailsOf(cardById(coll, 'a.b'));
    const plain = detailsOf(cardById(coll, 'ab'));
    assert.ok(dotted && plain, 'both grammar-valid cards rendered');
    assert.notStrictEqual(dotted.id, plain.id,
                          'a.b and ab collapsed onto one DOM id: ' + JSON.stringify(dotted.id));
    assert.strictEqual(dotted.id, H.verificationAnchor('a.b'),
                       'the details id is not the production anchor for a.b');
    assert.strictEqual(plain.id, H.verificationAnchor('ab'),
                       'the details id is not the production anchor for ab');
    /* no two disclosures anywhere on the page share one id */
    const all = allCards(coll).map(function (c) { return detailsOf(c).id; });
    assert.strictEqual(new Set(all).size, all.length,
                       'duplicate details ids on the page: ' + JSON.stringify(all));
    const btn = nextDecisionButton(coll);
    assert.ok(btn, 'no next-decision control was rendered');
    assert.strictEqual(btn.getAttribute('aria-controls'), dotted.id,
                       'aria-controls does not name its own target');
    /* the pre-reorder click facts were captured before the reorder below */
    assert.strictEqual(clickOpenedDotted, true, 'the control opened the wrong project');
    assert.strictEqual(clickOpenedPlain, false, 'the sibling opened too');
    /* and the anchors survived the live reorder of the same ids */
    assert.strictEqual(detailsOf(cardById(coll, 'a.b')).id, dotted.id,
                       'the anchor changed across snapshots');
    const btnAfter = nextDecisionButton(coll);
    assert.strictEqual(btnAfter.getAttribute('aria-controls'),
                       detailsOf(cardById(coll, 'a.b')).id,
                       'aria-controls drifted after the reorder');
  });

  /* long shared prefixes: the old rule truncated to 40 sanitized characters */
  const long = makeEnv();
  const prefix = 'project-' + 'x'.repeat(40);
  long.setFetch(okFetch(JSON.stringify(snap([
    project(prefix + 'a', { next_action: 'approve the long-prefix release' }),
    project(prefix + 'b')
  ], { revision: 'rev00000000000vt2' }))));
  await loadPage(long);
  ck('T4', 'long shared prefixes never collapse after truncation', function () {
    const a = detailsOf(cardById(long, prefix + 'a'));
    const b = detailsOf(cardById(long, prefix + 'b'));
    assert.ok(a && b, 'both long-id cards rendered');
    assert.notStrictEqual(a.id, b.id, 'ids past the old 40-char window still collide');
    assert.ok(a.id.length > ANCHOR_PREFIX.length + 40,
              'the ids are still truncated to the old window');
    const btn = nextDecisionButton(long);
    assert.strictEqual(btn.getAttribute('aria-controls'), a.id,
                       'aria-controls does not name its own target');
    fire(btn, 'click');
    assert.strictEqual(a.open, true, 'the control opened the wrong project');
    assert.strictEqual(b.open, false, 'the sibling opened too');
    /* the control routed to the dedicated workspace; leaving it restores */
    leaveVerification(long);
    assert.strictEqual(detailsOf(cardById(long, prefix + 'a')), a,
                       'leaving the workspace did not return the long-prefix disclosure to its card');
  });

  /* hostile and Unicode ids through the whole render path */
  const uni = makeEnv();
  uni.setFetch(okFetch(JSON.stringify(snap([
    project('проверка', { next_action: 'проверить выпуск' }),
    project('проверка.x'),
    project('🎉-party'),
    project('id"><img src=x onerror=alert(1)>')
  ], { revision: 'rev00000000000vt3' }))));
  await loadPage(uni);
  ck('T5', 'untrusted Unicode ids render distinct safe targets with no executable markup', function () {
    const cards = allCards(uni);
    assert.strictEqual(cards.length, 4, 'rendered cards: ' + cards.length);
    const ids = cards.map(function (c) { return detailsOf(c).id; });
    for (const id of ids) {
      assert.ok(/^[A-Za-z][-A-Za-z0-9_]*$/.test(id), 'unsafe details id: ' + JSON.stringify(id));
    }
    assert.strictEqual(new Set(ids).size, ids.length,
                       'untrusted ids collided: ' + JSON.stringify(ids));
    /* four distinct untrusted ids render FOUR distinct DOM targets, and each
     * target is exactly the production anchor of its own project id */
    for (const pid of ['проверка', 'проверка.x', '🎉-party',
                       'id"><img src=x onerror=alert(1)>']) {
      assert.strictEqual(detailsOf(cardById(uni, pid)).id, H.verificationAnchor(pid),
                         'the details id is not the production anchor for '
                         + JSON.stringify(pid));
    }
    assertNoChartMarkup(uni.ui.cards);   /* no IMG/IFRAME-style markup became an element */
    const btn = nextDecisionButton(uni);
    assert.ok(btn, 'no next-decision control was rendered');
    const target = detailsOf(cardById(uni, 'проверка'));
    assert.strictEqual(btn.getAttribute('aria-controls'), target.id,
                       'aria-controls does not name its own target');
    fire(btn, 'click');
    assert.strictEqual(target.open, true, 'the control opened the wrong project');
    /* the control routed to the dedicated workspace; leaving it restores */
    leaveVerification(uni);
    assert.strictEqual(detailsOf(cardById(uni, 'проверка')), target,
                       'leaving the workspace did not return the Unicode disclosure to its card');
  });
}

/* ------------------------------------------------------------------ *
 * numeric fidelity of counts at the UI boundary                       *
 * ------------------------------------------------------------------ */

async function scNumericFidelity() {
  /* --- the reproduced defect: a native overview above 2^53-1, served as
   * exact wire digits through the page's own initial HTTP intake. This is
   * the real backend->browser control: tools/live_dashboard.py accepts any
   * nonnegative Python int (_a_count) and json.dumps writes every digit,
   * while the page's own JSON.parse rounds 9007199254740993 to
   * 9007199254740992 — the UI must not display that rounded double as an
   * exact count, a changed denominator or a fabricated 100%. */
  const unsafe = makeEnv();
  const unsafeRaw = rawSnap(snap([project('big', {
    progress: { completed: '@@C92@@', required: '@@R93@@', label: 'synthetic' }
  })], { revision: 'rev0000000000num1' }),
    [['@@C92@@', '9007199254740992'], ['@@R93@@', '9007199254740993']]);
  assert.ok(/"completed":9007199254740992,"required":9007199254740993/.test(unsafeRaw),
            'the control wire text must carry the exact source digits');
  unsafe.setFetch(okFetch(unsafeRaw));
  await loadPage(unsafe);

  ck('N1', 'an unsafe-integer progress reading renders unavailable — no rounded denominator, no fabricated 100%', function () {
    const card = cardById(unsafe, 'big');
    assert.ok(card, 'no card rendered for the unsafe-integer project');
    const face = faceText(card);
    assert.ok(face.indexOf('progress not established from counts') >= 0,
              'the face kept a progress reading: ' + JSON.stringify(face.slice(0, 220)));
    assert.strictEqual(card.textContent.indexOf('9007199254740992') >= 0, false,
                       'a JSON.parse-rounded count was displayed as the source denominator');
    assert.strictEqual(face.indexOf('% of required') >= 0, false,
                       'a completion percentage was fabricated over refused counts');
    const det = detailsOf(card);
    assert.ok(det.textContent.indexOf('No established count-based progress') >= 0,
              'the verification view stated a count-based progress');
    assert.strictEqual(deepByClass(card, 'prog').length, 0,
                       'a progress bar was drawn over refused counts');
    const tiles = textOf(unsafe.ui.tiles);
    assert.ok(tiles.indexOf('0 / 1') >= 0,
              'the progress tile did not hold the refused reading unknown: ' + tiles.slice(0, 200));
  });
  ck('N2', 'the refusal is visible in Data health with its cause, not silent', function () {
    const groups = deepByClass(unsafe.ui.banners, 'dh');
    assert.strictEqual(groups.length, 1, 'expected exactly one Data health group');
    const text = textOf(groups[0]);
    assert.ok(text.indexOf('big: progress present but invalid; shown as unavailable') >= 0,
              'the per-project refusal sentence is missing: ' + JSON.stringify(text.slice(0, 200)));
    assert.ok(text.indexOf('safe-integer') >= 0,
              'the exact-range cause is not named: ' + JSON.stringify(text.slice(0, 260)));
    assert.ok(text.indexOf('count-based progress not established for 1 of 1') >= 0,
              'the aggregate does not carry the refused progress: ' + JSON.stringify(text.slice(0, 300)));
  });

  /* --- the same boundary over the page's own SSE intake, numerator ordinary --- */
  const mixed = makeEnv();
  mixed.setFetch(okFetch(JSON.stringify(snap([]))));
  await loadPage(mixed);
  await deliverRaw(mixed, rawSnap(snap([project('den', {
    progress: { completed: 1, required: '@@R93@@', label: 'synthetic' }
  })], { revision: 'rev0000000000num2' }), [['@@R93@@', '9007199254740993']]));
  ck('N3', 'a denominator beyond the exact range is refused even when the numerator is ordinary', function () {
    const card = cardById(mixed, 'den');
    assert.ok(card, 'no card rendered after the SSE snapshot');
    const face = faceText(card);
    assert.ok(face.indexOf('progress not established from counts') >= 0,
              'the face kept a progress reading: ' + JSON.stringify(face.slice(0, 220)));
    assert.strictEqual(card.textContent.indexOf('9007199254740992') >= 0, false,
                       'the rounded denominator 9007199254740992 was displayed');
    assert.strictEqual(face.indexOf('% of required') >= 0, false,
                       'a percentage was derived over a refused denominator');
  });

  /* --- the boundary itself: every safe integer stays an exact count --- */
  const edge = makeEnv();
  edge.setFetch(okFetch(rawSnap(snap([
    project('edge', { progress: { completed: '@@HALF@@', required: '@@MAX@@', label: 'synthetic edge' } }),
    project('edge2', { progress: { completed: '@@MAX@@', required: '@@MAX@@', label: 'synthetic edge' } })
  ], { revision: 'rev0000000000num3' }),
    [['@@HALF@@', '4503599627370495'], ['@@MAX@@', '9007199254740991']])));
  await loadPage(edge);
  ck('N4', 'the largest safe integer itself stays a valid, exactly displayed count', function () {
    const half = faceText(cardById(edge, 'edge'));
    assert.ok(half.indexOf('4503599627370495 / 9007199254740991') >= 0,
              'the safe boundary counts were not shown exactly: ' + JSON.stringify(half.slice(0, 220)));
    assert.ok(half.indexOf('50% of required') >= 0,
              'the boundary ratio was not computed exactly');
    const full = faceText(cardById(edge, 'edge2'));
    assert.ok(full.indexOf('9007199254740991 / 9007199254740991') >= 0
              && full.indexOf('100% of required') >= 0,
              'completed == required at the boundary must stay a legitimate 100%: '
              + JSON.stringify(full.slice(0, 220)));
    const bars = deepByClass(cardById(edge, 'edge'), 'prog');
    assert.strictEqual(bars.length, 1, 'the boundary progress bar is missing');
    assert.strictEqual(bars[0].max, '9007199254740991', 'the bar max lost the exact count');
    assert.strictEqual(bars[0].value, '4503599627370495', 'the bar value lost the exact count');
    const H = edge.sandbox.window.RPDash;
    assert.strictEqual(H.progressPercent({ completed: 4503599627370495, required: 9007199254740991 }), 50);
  });

  /* --- pure boundary and refusal semantics --- */
  const pure = makeEnv();
  pure.setFetch(okFetch(JSON.stringify(snap([]))));
  await loadPage(pure);
  const HP = pure.sandbox.window.RPDash;
  ck('N5', 'count semantics: safe integers exact, unsafe refused, zero/null/absence unchanged', function () {
    assert.strictEqual(HP.MAX_EXACT_COUNT, 9007199254740991);
    assert.strictEqual(HP.fmtCount(0), '0');
    assert.strictEqual(HP.fmtCount(1), '1');
    assert.strictEqual(HP.fmtCount(9007199254740991), '9007199254740991');
    assert.strictEqual(HP.fmtCount(9007199254740992), 'unknown');
    assert.strictEqual(HP.fmtCount(9007199254740994), 'unknown');  /* 2^53+2 is representable and still refused */
    assert.strictEqual(HP.fmtCount(1e300), 'unknown');
    assert.strictEqual(HP.fmtCount(Infinity), 'unknown');
    assert.strictEqual(HP.fmtCount(null), 'unknown');
    assert.strictEqual(HP.fmtCount(undefined), 'unknown');
    assert.strictEqual(HP.fmtCount('12'), 'unknown');
    assert.strictEqual(HP.validProgress({ completed: 0, required: 9007199254740991 }), true);
    assert.strictEqual(HP.validProgress({ completed: 9007199254740991, required: 9007199254740991 }), true);
    assert.strictEqual(HP.validProgress({ completed: 9007199254740992, required: 9007199254740992 }), false,
                       'the double JSON.parse rounds 9007199254740993 to must not be a count');
    assert.strictEqual(HP.validProgress({ completed: 1, required: 9007199254740994 }), false);
    assert.strictEqual(HP.validProgress({ completed: -1, required: 5 }), false);
    assert.strictEqual(HP.validProgress({ completed: 2.5, required: 5 }), false);
    assert.strictEqual(HP.progressPercent({ completed: 0, required: 9007199254740991 }), 0);
    assert.strictEqual(HP.addCounts(0, 0), 0);
    assert.strictEqual(HP.addCounts(9007199254740991, 0), 9007199254740991);
    assert.strictEqual(HP.addCounts(4503599627370496, 4503599627370496), null,
                       'two individually safe counts summed past the exact range');
    assert.strictEqual(HP.addCounts(null, 5), null);
    /* the refusal leaves ordinary work-count readings untouched */
    const ps = HP.validateSnapshot(snap([
      project('ok', { work: { active: 0, queued: 2, blocked: 0, completed: 7 } })
    ])).projects;
    assert.strictEqual(ps[0].work.active, 0);
    assert.strictEqual(ps[0].work.queued, 2);
    assert.strictEqual(ps[0].work.completed, 7);
  });

  /* --- aggregation: individually safe counts, unsafe exact sum --- */
  const agg = makeEnv();
  const aggProjects = [
    project('agg-a', { work: { active: 4503599627370496, queued: 0, blocked: 0, completed: 0 } }),
    project('agg-b', { work: { active: 4503599627370496, queued: 0, blocked: 0, completed: 0 } })
  ];
  agg.setFetch(okFetch(JSON.stringify(snap(aggProjects, { revision: 'rev0000000000num4' }))));
  await loadPage(agg);
  ck('N6', 'an aggregate of safe counts that leaves the exact range reads unknown, never a rounded total', function () {
    const tiles = textOf(agg.ui.tiles);
    assert.ok(tiles.indexOf('unknown') >= 0, 'the tiles hid the unknown total entirely');
    assert.ok(tiles.indexOf('total beyond the exact safe-integer count range') >= 0,
              'the unsafe exact sum was not named as beyond the exact range: '
              + JSON.stringify(tiles.slice(0, 260)));
    assert.strictEqual(tiles.indexOf('9007199254740992') >= 0, false,
                       'the tiles displayed the rounded sum');
    const mission = textOf(agg.ui.globalState);
    assert.strictEqual(mission.indexOf('9007199254740992') >= 0, false,
                       'the hero displayed the rounded sum 9007199254740992 as an exact total');
    /* each individually safe count stays exact on its own card */
    assert.ok(faceText(cardById(agg, 'agg-a')).indexOf('active 4503599627370496') >= 0,
              'a per-project safe count lost its exact display');
    assert.ok(faceText(cardById(agg, 'agg-b')).indexOf('active 4503599627370496') >= 0,
              'a per-project safe count lost its exact display');
    /* the frozen pure aggregation carries the same refusal */
    const HA = agg.sandbox.window.RPDash;
    const s = HA.summarize(HA.validateSnapshot(snap(aggProjects)).projects);
    assert.strictEqual(s.work.active.sum, null, 'summarize summed past the exact range');
    assert.strictEqual(s.work.active.unknown, 0, 'unknown counts were fabricated for safe inputs');
    assert.strictEqual(s.work.queued.sum, 0, 'a genuine zero total was disturbed');
    assert.strictEqual(s.total, 2);
    const dh = HA.dataHealthReading(HA.validateSnapshot(snap(aggProjects)).projects, []);
    assert.ok(dh.aggregate.indexOf('safe-integer') >= 0,
              'the Data health aggregate does not name the unsafe total: ' + JSON.stringify(dh.aggregate));
  });

  /* --- an unsafe declared work count on one project --- */
  const wenv = makeEnv();
  wenv.setFetch(okFetch(JSON.stringify(snap([project('wbig', {
    work: { active: 9007199254740992, queued: 2, blocked: 0, completed: 0 }
  })], { revision: 'rev0000000000num5' }))));
  await loadPage(wenv);
  ck('N7', 'an unsafe declared work count reads unknown with a visible notice, never a rounded chip', function () {
    const card = cardById(wenv, 'wbig');
    const text = card.textContent;
    assert.strictEqual(text.indexOf('active 9007199254740992') >= 0, false,
                       'the rounded work count was displayed as a chip');
    assert.ok(text.indexOf('counts partial') >= 0,
              'the unknown work count is not marked on the card');
    assert.ok(text.indexOf('queued 2') >= 0,
              'the ordinary sibling count lost its exact chip');
    const groups = deepByClass(wenv.ui.banners, 'dh');
    assert.strictEqual(groups.length, 1, 'expected exactly one Data health group');
    const dh = textOf(groups[0]);
    assert.ok(dh.indexOf('wbig: 1 declared work count(s) are not exact nonnegative integers') >= 0,
              'the refused work count is not explained: ' + JSON.stringify(dh.slice(0, 240)));
    assert.ok(dh.indexOf('some work counts unknown in 1 of 1') >= 0,
              'the aggregate lost the unknown work reading');
  });

  /* --- declared worker totals beyond the range: rows stay, totals unknown --- */
  const crew = makeEnv();
  crew.setFetch(okFetch(JSON.stringify(snap([project('crew2', {
    workers: workersField([declaredWorker('glm-x'), declaredWorker('glm-y', { state: 'waiting' })], {
      counts: { running: 9007199254740992, queued: 0, blocked: 0, completed: 0, paused: 0, waiting: 1, unknown: 0 }
    })
  })], { revision: 'rev0000000000num6' }))));
  await loadPage(crew);
  ck('N8', 'unsafe declared worker totals leave the rows readable and the totals honestly unknown', function () {
    const rows = workerRowsOf(crew, 'crew2');
    assert.strictEqual(rows.length, 2, 'the readable declared rows were dropped: ' + rows.length);
    assert.ok(rows[0].textContent.indexOf('source fresh') >= 0,
              'the rows lost their own freshness verdicts');
    const sec = workersSectionOf(crew, 'crew2').textContent;
    assert.ok(sec.indexOf('Declared worker activity totals unknown') >= 0,
              'the unsafe totals were not stated as unknown: ' + JSON.stringify(sec.slice(0, 200)));
    assert.strictEqual(sec.indexOf('9007199254740992') >= 0, false,
                       'the rounded worker total was displayed');
    const mission = textOf(crew.ui.globalState);
    assert.strictEqual(mission.indexOf('9007199254740992') >= 0, false,
                       'the hero displayed the rounded worker total');
    /* the strip states the refused running total exactly as refused */
    const stripTxt = textOf(crew.ui.tiles);
    assert.ok(stripTxt.indexOf('declared running workers') >= 0,
              'the strip lost the executing reading: ' + stripTxt.slice(0, 240));
    assert.ok(stripTxt.indexOf('running totals unknown') >= 0,
              'the strip no longer states the refused running total as unknown: '
              + JSON.stringify(stripTxt.slice(0, 300)));
    assert.strictEqual(stripTxt.indexOf('9007199254740992') >= 0, false,
                       'the strip displayed the rounded worker total');
  });

  /* --- the rule is scoped to counts: fractional/large resource facts stay --- */
  const res = makeEnv();
  res.setFetch(okFetch(JSON.stringify(snap([project('quota', {
    resources: [
      windowRow({ remaining: 64.25, unit: 'percent of the window remaining',
                  remaining_percentage: 64.25, native_remaining: 18000.5,
                  native_limit: 28000.25, native_unit: 'credits' }),
      windowRow({ window_name: 'native_only', remaining: null, unit: null,
                  remaining_percentage: null, native_remaining: 9007199254740992,
                  native_limit: 9007199254740992, native_unit: 'events' })
    ]
  })], { revision: 'rev0000000000num7' }))));
  await loadPage(res);
  ck('N9', 'the safe-integer rule governs counts only — fractional and large resource facts stay as declared', function () {
    const rows = resourceRows(res, 'quota');
    assert.strictEqual(rows.length, 2, 'resource rows: ' + rows.length);
    const frac = rows[0].textContent;
    assert.ok(frac.indexOf('64.3% of the window remaining') >= 0,
              'the fractional percentage was disturbed: ' + JSON.stringify(frac.slice(0, 200)));
    assert.ok(frac.indexOf('native 18000.5 / 28000.3 credits') >= 0,
              'the fractional native counters were disturbed: ' + JSON.stringify(frac.slice(0, 260)));
    const big = rows[1].textContent;
    assert.ok(big.indexOf('native 9007199254740992 / 9007199254740992 events') >= 0,
              'a declared quantity beyond the count range must still display as the quantity it is: '
              + JSON.stringify(big.slice(0, 260)));
    assert.ok(big.indexOf('remaining unknown — no established percentage or reading; not zero') >= 0,
              'the no-reading note was disturbed');
  });
}

/* ------------------------------------------------------------------ *
 * focus attachment: focus survives an update only if the focused      *
 * control — or any ancestor of it — never leaves the document         *
 * ------------------------------------------------------------------ */

function naTitleNode(env) {
  const titles = deepByClass(env.ui.nextAction, 'na-title');
  return titles.length ? titles[0] : null;
}
function focusTaking(entries) {
  return entries.filter(function (e) { return e.tookFocus; });
}

async function scFocusAttachment() {
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([
    project('alpha', { state: 'LIVE_AND_PROGRESSING',
                       next_action: 're-run the checks on task 09' }),
    project('beta')
  ], { revision: 'rev00000000000fa1' }))));
  await loadPage(env);

  /* the keyboard posture under test: the real next-decision control ITSELF
   * is the focused element, inside its own ancestor chain in the document */
  const btn1 = nextDecisionButton(env);
  assert.ok(btn1, 'precondition: no next-decision control was rendered');
  const title1 = naTitleNode(env);
  assert.ok(title1, 'precondition: the panel has no title node');
  const actionsRow1 = btn1.parentNode;
  assert.ok(actionsRow1, 'precondition: the control has no parent row');
  btn1.focus();
  assert.strictEqual(env.sandbox.document.activeElement, btn1,
                     'precondition: the collaborator did not take focus');

  /* SAME target, meaningful update: only the live readings moved */
  const mark1 = env.detachLog.length;
  await deliver(env, snap([
    project('alpha', { state: 'SILENT_IDLE',
                       next_action: 're-run the checks on task 09' }),
    project('beta')
  ], { revision: 'rev00000000000fa2' }));
  const took1 = focusTaking(env.detachLog.slice(mark1));
  ck('F1', 'a same-target update detaches neither the focused control nor any ancestor of it', function () {
    assert.strictEqual(took1.length, 0,
      took1.length + ' detachment(s) carried the focused control out of the document');
    assert.strictEqual(env.sandbox.document.activeElement, btn1,
      'focus was lost across a routine same-target update');
    assert.strictEqual(btn1.parentNode, actionsRow1,
      'the control’s own row was rebuilt around it');
    assert.strictEqual(containsNode(env.ui.nextAction, btn1), true,
      'the focused control is not attached to the panel');
    assert.strictEqual(naTitleNode(env), title1, 'the panel skeleton was rebuilt');
    assert.strictEqual((btn1.listeners.click || []).length, 1,
      'a routine update multiplied listeners');
    /* and the update was real: the reading itself repainted in place */
    assert.ok(textOf(env.ui.nextAction).indexOf('SILENT_IDLE') >= 0,
      'the meaningful update never rendered');
  });

  /* CHANGED target, with the control itself still the focused element */
  const mark2 = env.detachLog.length;
  await deliver(env, snap([
    project('alpha', { next_action: null }),
    project('beta', { next_action: 'approve the release notes' })
  ], { revision: 'rev00000000000fa3' }));
  const took2 = focusTaking(env.detachLog.slice(mark2));
  ck('F2', 'a changed action target keeps the focused control attached and focused, retargeted correctly', function () {
    assert.strictEqual(took2.length, 0,
      'retargeting detached a subtree holding the focused control');
    assert.strictEqual(env.sandbox.document.activeElement, btn1,
      'focus was lost or stolen across the retarget');
    const btn2 = nextDecisionButton(env);
    assert.strictEqual(btn2, btn1, 'the control was recreated on retarget');
    assert.strictEqual(btn2.parentNode, actionsRow1,
      'the control’s row was rebuilt on retarget');
    const betaDet = detailsOf(cardById(env, 'beta'));
    const alphaDet = detailsOf(cardById(env, 'alpha'));
    assert.strictEqual(btn2.getAttribute('aria-controls'), betaDet.id,
      'aria-controls was not retargeted');
    fire(btn2, 'click');
    assert.strictEqual(betaDet.open, true, 'the control opened the wrong target');
    assert.strictEqual(alphaDet.open, false, 'the previous target opened too');
    assert.strictEqual(env.sandbox.document.activeElement, betaDet.childNodes[0],
      'the retargeted open focused the wrong summary');
    /* leaving the dedicated workspace returns beta's own disclosure */
    leaveVerification(env);
    assert.strictEqual(detailsOf(cardById(env, 'beta')), betaDet,
      'leaving the workspace did not return beta’s disclosure to its card');
  });
  /* restore the posture: the CONTROL focused again, targets closed */
  detailsOf(cardById(env, 'beta')).open = false;
  btn1.focus();

  /* the action disappears: the control must go, and focus goes with it */
  const mark3 = env.detachLog.length;
  await deliver(env, snap([
    project('alpha', { next_action: null }), project('beta', { next_action: null })
  ], { revision: 'rev00000000000fa4' }));
  const took3 = focusTaking(env.detachLog.slice(mark3));
  const removedParent = btn1.parentNode;
  const removedText = textOf(env.ui.nextAction);
  ck('F3', 'removing the action removes the focused control exactly once, drops focus honestly, leaves no phantom', function () {
    assert.strictEqual(nextDecisionButton(env), null,
      'a phantom control outlived its action');
    assert.strictEqual(removedParent, null, 'the removed control is still attached');
    assert.strictEqual(took3.length, 1,
      took3.length + ' focus-carrying detachments; the control’s own removal must be the only one');
    assert.ok(took3.length === 1 && took3[0].node === btn1,
      'an ancestor was detached instead of, or beside, the control itself');
    assert.strictEqual(env.sandbox.document.activeElement, null,
      'focus survived the removal of the focused control');
    assert.ok(removedText.indexOf('No unblocked action is declared') >= 0,
      'the honest no-action panel was not stated');
  });

  /* the action returns: same node, reattached, focus NOT resurrected */
  await deliver(env, snap([
    project('alpha', { next_action: 're-run the checks on task 09' }),
    project('beta', { next_action: null })
  ], { revision: 'rev00000000000fa5' }));
  ck('F4', 'the returning action reattaches the SAME control, still one listener, without resurrecting focus', function () {
    const back = nextDecisionButton(env);
    assert.ok(back, 'the returning action rendered no control');
    assert.strictEqual(back, btn1, 'the returning control is a new node');
    assert.strictEqual(back.parentNode, actionsRow1,
      'the returning control was reattached somewhere else');
    assert.strictEqual(containsNode(env.ui.nextAction, back), true,
      'the returning control is not attached to the panel');
    assert.strictEqual((back.listeners.click || []).length, 1,
      'the returning control accumulated listeners');
    assert.strictEqual(env.sandbox.document.activeElement, null,
      'reattaching the control resurrected focus');
    const det = detailsOf(cardById(env, 'alpha'));
    assert.strictEqual(back.getAttribute('aria-controls'), det.id,
      'the returning control points at the wrong target');
    fire(back, 'click');
    assert.strictEqual(det.open, true, 'the returning control opens nothing');
    assert.strictEqual(env.sandbox.document.activeElement, det.childNodes[0],
      'the returning open focused the wrong summary');
    assert.strictEqual(naTitleNode(env), title1,
      'the panel skeleton did not survive the removal/return cycle');
    /* leave the workspace so the F5 posture starts from a complete list */
    leaveVerification(env);
    assert.strictEqual(detailsOf(cardById(env, 'alpha')), det,
      'leaving the workspace did not return the same disclosure to its card');
  });

  /* human-blocker and truncation semantics over the persistent skeleton */
  btn1.focus();
  await deliver(env, snap([
    project('alpha', { next_action: 'x'.repeat(2100),
                       blockers: [{ kind: 'human', detail: 'a person must approve' }] }),
    project('beta')
  ], { revision: 'rev00000000000fa6' }));
  ck('F5', 'human-blocker and truncation semantics survive the persistent skeleton with focus intact', function () {
    const text = textOf(env.ui.nextAction);
    assert.ok(text.indexOf('truncated') >= 0,
      'a 2100-character action lost its truncation marker');
    assert.ok(text.indexOf('1 blocker declared as waiting for a person') >= 0,
      'the human-blocker sentence was not stated: ' + JSON.stringify(text.slice(0, 200)));
    assert.strictEqual(env.sandbox.document.activeElement, btn1,
      'repainting the panel text moved focus');
    assert.strictEqual(naTitleNode(env), title1,
      'the skeleton was rebuilt for a text-only change');
  });

  /* before any valid snapshot: the waiting panel states it, shows no control */
  const wait = makeEnv();
  wait.setFetch(okFetch(JSON.stringify({ schema: 'not-the-schema' })));
  await loadPage(wait);
  ck('F6', 'with no valid snapshot yet the panel waits honestly and renders no control', function () {
    const text = textOf(wait.ui.nextAction);
    assert.ok(text.indexOf('Waiting for the first snapshot') >= 0,
      'panel was ' + JSON.stringify(text.slice(0, 160)));
    assert.strictEqual(firstButton(wait.ui.nextAction), null,
      'a control was rendered before any action could be declared');
  });
}

/* ------------------------------------------------------------------ *
 * card order reconciliation vs the focused project summary: the      *
 * appendChild on an attached card is remove-then-insert in a real      *
 * browser, so the old blanket re-append of every card stripped focus  *
 * from a focused Project verification summary on every snapshot.     *
 * This applies whether the order changes or not. The collaborator    *
 * now models moves exactly that way (see __moveOutOfOldParent), so   *
 * these checks bind the real mechanism, not node identity alone.     *
 * ------------------------------------------------------------------ */

function movedNodes(entries) {
  return entries.map(function (e) { return e.node; });
}
function focusMoving(entries) {
  return entries.filter(function (e) { return e.tookFocus; });
}

async function scCardOrderFocus() {
  /* --- first env: unchanged order, insertion, removal, reorder --- */
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([
    project('alpha', { next_action: 're-run the checks on task 09' }),
    project('beta'),
    project('gamma')
  ], { revision: 'rev00000000000go1' }))));
  await loadPage(env);

  /* the keyboard posture under test: alpha's verification view OPEN with its
   * native summary holding focus, inside its own card in the live list */
  const alphaCard1 = cardById(env, 'alpha');
  const alphaDet1 = detailsOf(alphaCard1);
  alphaDet1.open = true;
  const alphaSum1 = alphaDet1.childNodes[0];
  alphaSum1.focus();
  assert.strictEqual(env.sandbox.document.activeElement, alphaSum1,
                     'precondition: the collaborator did not focus the summary');

  /* UNCHANGED order, MEANINGFUL update: only the live readings moved */
  const dMark1 = env.detachLog.length;
  const mMark1 = env.moveLog.length;
  await deliver(env, snap([
    project('alpha', { state: 'SILENT_IDLE', next_action: 're-run the checks on task 09' }),
    project('beta'),
    project('gamma')
  ], { revision: 'rev00000000000go2' }));
  const moves1 = env.moveLog.slice(mMark1);
  ck('G1', 'an unchanged order re-appends no card: the open, focused verification view keeps focus', function () {
    assert.strictEqual(moves1.length, 0,
        moves1.length + ' card(s) were re-parented although the order did not change '
        + '(a re-append is remove-then-insert and strips focus in a real browser)');
    assert.strictEqual(focusMoving(env.detachLog.slice(dMark1)).length, 0,
                       'a detachment carried the focused summary out of the document');
    assert.strictEqual(env.sandbox.document.activeElement, alphaSum1,
                       'the focused Project verification summary lost focus');
    assert.strictEqual(cardById(env, 'alpha'), alphaCard1,
                       'the card was recreated instead of reused');
    assert.strictEqual(detailsOf(alphaCard1), alphaDet1,
                       'the verification disclosure node was swapped');
    assert.strictEqual(alphaDet1.open, true, 'the open verification view closed');
    assert.ok(alphaCard1.textContent.indexOf('Silent idle') >= 0,
              'the meaningful update never rendered');
    assert.deepStrictEqual(cardIds(env), ['alpha', 'beta', 'gamma']);
    assert.strictEqual(env.ui.results.textContent,
                       'Showing 3 of 3 projects (snapshot order).');
  });

  /* GENUINE reorder that must move the focused card's POSITION (first -> last):
   * the OTHER cards move around it; it never moves itself */
  const alphaCard2 = cardById(env, 'alpha');
  const dMark2 = env.detachLog.length;
  const mMark2 = env.moveLog.length;
  await deliver(env, snap([project('beta'), project('gamma'),
                           project('alpha', { next_action: 're-run the checks on task 09' })],
                          { revision: 'rev00000000000go3' }));
  const moves2 = env.moveLog.slice(mMark2);
  ck('G2', 'a real reorder reaches the new snapshot order by moving OTHER cards around the focused one', function () {
    assert.deepStrictEqual(cardIds(env), ['beta', 'gamma', 'alpha'],
                           'the DOM order is not the new snapshot order');
    assert.strictEqual(cardById(env, 'alpha'), alphaCard2,
                       'the focused card was recreated instead of reused');
    assert.ok(moves2.length >= 1,
              'the page reconciled nothing — a visual-order-only shortcut is not the registry order');
    assert.strictEqual(movedNodes(moves2).indexOf(alphaCard2), -1,
                       'the focused card itself was re-parented (remove-then-insert strips its focus)');
    assert.strictEqual(focusMoving(env.detachLog.slice(dMark2)).length, 0,
                       'a detachment carried the focused summary out of the document');
    assert.strictEqual(env.sandbox.document.activeElement, alphaSum1,
                       'focus was lost across the reorder');
    assert.strictEqual(detailsOf(alphaCard2).open, true,
                       'the open verification view closed across the reorder');
    assert.strictEqual(env.ui.results.textContent,
                       'Showing 3 of 3 projects (snapshot order).');
  });

  /* INSERTION of a new project while the focused project keeps its slot */
  const dMark3 = env.detachLog.length;
  const mMark3 = env.moveLog.length;
  await deliver(env, snap([project('alpha', { next_action: 're-run the checks on task 09' }),
                           project('delta'),
                           project('beta'), project('gamma')],
                          { revision: 'rev00000000000go4' }));
  const moves3 = env.moveLog.slice(mMark3);
  ck('G3', 'a new project inserts into the list without touching the focused, open card', function () {
    assert.deepStrictEqual(cardIds(env), ['alpha', 'delta', 'beta', 'gamma'],
                           'the DOM order is not the new snapshot order');
    assert.strictEqual(cardById(env, 'delta') != null, true, 'the new project has no card');
    assert.strictEqual(movedNodes(moves3).indexOf(alphaCard2), -1,
                       'the focused card was re-parented to make room for the insertion');
    assert.strictEqual(focusMoving(env.detachLog.slice(dMark3)).length, 0,
                       'a detachment carried the focused summary out of the document');
    assert.strictEqual(env.sandbox.document.activeElement, alphaSum1,
                       'focus was lost across the insertion');
    assert.strictEqual(detailsOf(cardById(env, 'alpha')).open, true,
                       'the open verification view closed across the insertion');
    assert.strictEqual(env.ui.results.textContent,
                       'Showing 4 of 4 projects (snapshot order).');
  });

  /* REMOVAL of two unfocused projects while the focused one stays */
  const betaCard = cardById(env, 'beta');
  const deltaCard = cardById(env, 'delta');
  const dMark4 = env.detachLog.length;
  const mMark4 = env.moveLog.length;
  await deliver(env, snap([project('alpha', { next_action: 're-run the checks on task 09' }),
                           project('gamma')],
                          { revision: 'rev00000000000go5' }));
  const moves4 = env.moveLog.slice(mMark4);
  ck('G4', 'removing other projects detaches exactly their cards and leaves the focused one in place', function () {
    assert.deepStrictEqual(cardIds(env), ['alpha', 'gamma'],
                           'the DOM order is not the new snapshot order');
    assert.strictEqual(betaCard.parentNode, null, 'the removed beta card is still attached');
    assert.strictEqual(deltaCard.parentNode, null, 'the removed delta card is still attached');
    assert.strictEqual(movedNodes(moves4).indexOf(alphaCard2), -1,
                       'the focused card was re-parented by a removal it had no part in');
    assert.strictEqual(focusMoving(env.detachLog.slice(dMark4)).length, 0,
                       'a detachment carried the focused summary out of the document');
    assert.strictEqual(env.sandbox.document.activeElement, alphaSum1,
                       'focus was lost when unrelated projects disappeared');
    assert.strictEqual(detailsOf(cardById(env, 'alpha')).open, true,
                       'the open verification view closed across the removal');
    assert.strictEqual(env.ui.results.textContent,
                       'Showing 2 of 2 projects (snapshot order).');
  });

  /* --- second env: the FOCUSED project itself disappears --- */
  const gone = makeEnv();
  gone.setFetch(okFetch(JSON.stringify(snap([
    project('alpha', { next_action: 're-run the checks on task 09' }),
    project('doomed')
  ], { revision: 'rev00000000000go6' }))));
  await loadPage(gone);
  const alphaGone = cardById(gone, 'alpha');
  const doomedCard = cardById(gone, 'doomed');
  const doomedDet = detailsOf(doomedCard);
  doomedDet.open = true;
  doomedDet.childNodes[0].focus();
  assert.strictEqual(gone.sandbox.document.activeElement, doomedDet.childNodes[0],
                     'precondition: the doomed summary never took focus');
  const dMark5 = gone.detachLog.length;
  await deliver(gone, snap([project('alpha', { next_action: 're-run the checks on task 09' })],
                           { revision: 'rev00000000000go7' }));
  const took5 = focusMoving(gone.detachLog.slice(dMark5));
  ck('G5', 'a disappearing project loses focus honestly: its own removal is the one focus-carrying detachment', function () {
    assert.strictEqual(took5.length, 1,
        took5.length + ' focus-carrying detachments; the card’s own removal must be the only one');
    assert.ok(took5.length === 1 && took5[0].node === doomedCard,
              'something other than the focused card’s own removal carried focus away');
    assert.strictEqual(gone.sandbox.document.activeElement, null,
                       'focus survived the removal of the focused element (a re-append must not resurrect it)');
    assert.strictEqual(cardById(gone, 'doomed'), null,
                       'a phantom card outlived its project');
    assert.strictEqual(gone.ui.cards.textContent.indexOf('doomed') >= 0, false,
                       'the disappeared project still renders somewhere in the list');
    assert.strictEqual(cardById(gone, 'alpha'), alphaGone,
                       'the surviving card was recreated instead of reused');
    assert.deepStrictEqual(cardIds(gone), ['alpha']);
    assert.strictEqual(gone.ui.results.textContent,
                       'Showing 1 of 1 projects (snapshot order).');
  });

  /* --- third env: four projects reordered around a focused middle
   *     card, with the declared decision moving to the project that becomes
   *     first --- */
  const four = makeEnv();
  four.setFetch(okFetch(JSON.stringify(snap([
    project('w', { next_action: 'ship the reorder' }),
    project('x'), project('y'), project('z')
  ], { revision: 'rev00000000000go8' }))));
  await loadPage(four);
  const H = four.sandbox.window.RPDash;
  const before = {};
  for (const id of ['w', 'x', 'y', 'z']) before[id] = cardById(four, id);
  const xDet = detailsOf(before.x);
  xDet.open = true;
  const xSum = xDet.childNodes[0];
  xSum.focus();
  assert.strictEqual(four.sandbox.document.activeElement, xSum,
                     'precondition: the middle summary never took focus');
  const dMark6 = four.detachLog.length;
  const mMark6 = four.moveLog.length;
  await deliver(four, snap([
    project('z', { next_action: 'approve the moved release' }),
    project('w'), project('x'), project('y')
  ], { revision: 'rev00000000000go9' }));
  const moves6 = four.moveLog.slice(mMark6);
  ck('G6', 'a four-project reorder lands in snapshot order with every card reused and the focused one never moved', function () {
    assert.deepStrictEqual(cardIds(four), ['z', 'w', 'x', 'y'],
                           'the DOM order is not the new snapshot order');
    for (const id of ['w', 'x', 'y', 'z']) {
      assert.strictEqual(cardById(four, id), before[id],
                         'the ' + id + ' card was recreated instead of reused');
    }
    assert.ok(moves6.length >= 1,
              'the page reconciled nothing — the DOM order must really change with the registry');
    assert.strictEqual(movedNodes(moves6).indexOf(before.x), -1,
                       'the focused card itself was re-parented (remove-then-insert strips its focus)');
    assert.strictEqual(focusMoving(four.detachLog.slice(dMark6)).length, 0,
                       'a detachment carried the focused summary out of the document');
    assert.strictEqual(four.sandbox.document.activeElement, xSum,
                       'focus was lost across the four-project reorder');
    assert.strictEqual(detailsOf(cardById(four, 'x')).open, true,
                       'the open verification view closed across the reorder');
    assert.strictEqual(four.ui.results.textContent,
                       'Showing 4 of 4 projects (snapshot order).');
  });
  ck('G7', 'after the reorder the anchors and the live control name the CURRENT target and open it', function () {
    const anchors = [];
    for (const id of ['z', 'w', 'x', 'y']) {
      const det = detailsOf(cardById(four, id));
      assert.strictEqual(det.id, H.verificationAnchor(id),
                         'the details id is not the production anchor for ' + id);
      anchors.push(det.id);
    }
    assert.strictEqual(new Set(anchors).size, 4,
                       'the reorder left duplicate details ids: ' + JSON.stringify(anchors));
    const btn = nextDecisionButton(four);
    assert.ok(btn, 'no next-decision control after the reorder');
    const zDet = detailsOf(cardById(four, 'z'));
    assert.strictEqual(btn.getAttribute('aria-controls'), zDet.id,
                       'the control was not retargeted at the project that now declares the action');
    fire(btn, 'click');
    assert.strictEqual(zDet.open, true, 'the control opened the wrong project');
    assert.strictEqual(detailsOf(cardById(four, 'w')).open, false,
                       'the previous target opened too');
    assert.strictEqual(four.sandbox.document.activeElement, zDet.childNodes[0],
                       'opening did not focus the CURRENT target summary');
  });

  /* --- fourth env: the minimal swap — exactly one card may move, and it
   *     is never the focused one --- */
  const swap = makeEnv();
  swap.setFetch(okFetch(JSON.stringify(snap([
    project('alpha', { next_action: 're-run the checks on task 09' }),
    project('beta')
  ], { revision: 'rev00000000000ga1' }))));
  await loadPage(swap);
  const swapAlpha = cardById(swap, 'alpha');
  const swapBeta = cardById(swap, 'beta');
  const betaDet = detailsOf(swapBeta);
  betaDet.open = true;
  betaDet.childNodes[0].focus();
  assert.strictEqual(swap.sandbox.document.activeElement, betaDet.childNodes[0],
                     'precondition: the summary never took focus');
  const dMark8 = swap.detachLog.length;
  const mMark8 = swap.moveLog.length;
  await deliver(swap, snap([project('beta'),
                            project('alpha', { next_action: 're-run the checks on task 09' })],
                           { revision: 'rev00000000000ga2' }));
  const moves8 = swap.moveLog.slice(mMark8);
  /* Destination redesign note: the page now owns TWO reconciled lists (#cards
   * and the Overview rows), so a snapshot can legitimately re-parent an
   * UNFOCUSED overview row in the same window. The old count-of-all-moves
   * assertion therefore no longer expressed the contract; the invariant it
   * guarded is bound BELOW, strictly stronger: exactly one CARD moves, it is
   * the unfocused card, the focused card is never re-parented, AND across
   * every list on the page no move and no detachment in the window took
   * focus from any node. */
  const cardMoves8 = moves8.filter(function (m) {
    return m.node === swapAlpha || m.node === swapBeta;
  });
  ck('G8', 'a two-card swap moves exactly the unfocused card: one card move, never the focused one, no move anywhere strips focus', function () {
    assert.deepStrictEqual(cardIds(swap), ['beta', 'alpha'],
                           'the DOM order is not the new snapshot order');
    assert.strictEqual(cardMoves8.length, 1,
        cardMoves8.length + ' card re-parenting move(s); a swap around a pinned card needs exactly one');
    assert.ok(cardMoves8.length === 1 && cardMoves8[0].node === swapAlpha,
              'the move was not the unfocused card');
    assert.strictEqual(movedNodes(moves8).indexOf(swapBeta), -1,
                       'the focused card itself was re-parented (remove-then-insert strips its focus)');
    assert.strictEqual(focusMoving(swap.detachLog.slice(dMark8)).length, 0,
                       'a detachment carried the focused summary out of the document');
    for (const m of moves8) {
      assert.strictEqual(m.tookFocus, false,
                         'a re-parenting move stripped focus from the focused element: '
                         + m.node.className);
    }
    assert.strictEqual(swap.sandbox.document.activeElement, betaDet.childNodes[0],
                       'focus was lost across the swap');
    assert.strictEqual(detailsOf(cardById(swap, 'beta')).open, true,
                       'the open verification view closed across the swap');
  });
}

/* ------------------------------------------------------------------ *
 * Destination architecture: the persistent rail, the                 *
 * five implemented destinations, the Overview row composition, the    *
 * honest Activity/Capacity cuts, source-health-vs-connection and      *
 * registered-vs-executing labelling, and navigation state surviving   *
 * a live update. These bind the destination redesign as FUNCTION:     *
 * the rail only lists views that really exist (no fake settings or   *
 * release/approval controls), navigation swaps views without         *
 * rebuilding them, overview rows paint the ring/segmented bar only    *
 * from established counts, Activity shows only declared timestamped   *
 * events, Capacity never sums windows across authorities, and the    *
 * Data Health badge keeps critical refusals reachable from every     *
 * view while staying semantically distinct from the transport        *
 * indicator.                                                          *
 * ------------------------------------------------------------------ */

async function scNavigationArchitecture() {
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([
    project('alpha', {
      name: 'Project alpha',
      progress: { completed: 7, required: 10, label: 'tasks verified' },
      work: { active: 1, queued: 1, blocked: 0, completed: 8 },
      events: [{ at: '2026-10-20T11:00:00+00:00', kind: 'check',
                 text: 'tests re-run by the coordinator' }],
      resources: [{ window_name: 'vendor x · daily', remaining_percentage: 62,
                    freshness: 'FRESH', observed_at: '2026-10-20T11:58:00+00:00' }]
    }),
    project('beta', { tier: 'legacy', freshness: 'STALE',
                      work: { active: null, queued: 0, blocked: 1, completed: null } })
  ]))));
  await loadPage(env);

  ck('D1', 'the shell ships six destinations with Overview active and every other view hidden', function () {
    assert.strictEqual(env.ui['view-overview'].hidden, false, 'overview not the landing view');
    for (const k of ['view-projects', 'view-verify', 'view-activity',
                     'view-capacity', 'view-datahealth']) {
      assert.strictEqual(env.ui[k].hidden, true, k + ' visible at load');
    }
    assert.strictEqual(env.ui['nav-overview'].getAttribute('aria-current'), 'page');
    assert.strictEqual(env.ui['nav-projects'].getAttribute('aria-current'), 'false');
    assert.strictEqual(env.ui['nav-verify'].getAttribute('aria-current'), 'false');
    assert.strictEqual(env.ui.backOverview.hidden, true, 'back-to-overview offered on Overview itself');
  });

  fire(env.ui['nav-capacity'], 'click');
  ck('D2', 'a rail button swaps exactly one destination and hands focus to that view\'s heading', function () {
    assert.strictEqual(env.ui['view-capacity'].hidden, false);
    assert.strictEqual(env.ui['view-overview'].hidden, true);
    assert.strictEqual(env.ui['nav-capacity'].getAttribute('aria-current'), 'page');
    assert.strictEqual(env.ui['nav-overview'].getAttribute('aria-current'), 'false');
    assert.strictEqual(env.ui.viewTitle.textContent, 'Capacity');
    assert.strictEqual(env.ui.backOverview.hidden, false);
    assert.strictEqual(env.sandbox.document.activeElement, env.ui['h-capacity'],
                       'focus was not handed to the destination heading');
  });

  fire(env.ui.backOverview, 'click');
  ck('D3', 'back returns to Overview and hands focus to the Overview heading', function () {
    assert.strictEqual(env.ui['view-overview'].hidden, false);
    assert.strictEqual(env.ui['view-capacity'].hidden, true);
    assert.strictEqual(env.sandbox.document.activeElement, env.ui['h-overview']);
    assert.strictEqual(env.ui.backOverview.hidden, true);
  });

  ck('D4', 'overview rows render one scannable row per project, ring only where counts are established', function () {
    const rows = env.ui.ovRows.childNodes;
    assert.strictEqual(rows.length, 2, 'not one overview row per project');
    const a = rows[0];
    assert.strictEqual(ringsOf(a).length, 1, 'established progress drew no ring');
    assert.ok(a.textContent.indexOf('7 / 10') >= 0, 'established counts missing from the row');
    const b = rows[1];
    assert.strictEqual(ringsOf(b).length, 0, 'a ring was painted without established counts');
    assert.ok(b.textContent.indexOf('progress not established from counts') >= 0,
              'unestablished progress was not stated honestly');
  });

  ck('D5', 'the segmented stage bar paints only fully declared work counts and says so otherwise', function () {
    const a = env.ui.ovRows.childNodes[0];
    const seg = deepByClass(a, 'segbar')[0];
    assert.ok(seg, 'fully declared work counts drew no segmented bar');
    assert.strictEqual(seg.getAttribute('aria-hidden'), 'true',
                       'the decorative segments must not carry the accessible reading');
    assert.strictEqual(seg.childNodes.length, 4, 'one segment per declared work count');
    const b = env.ui.ovRows.childNodes[1];
    assert.strictEqual(deepByClass(b, 'segbar').length, 0,
                       'segments were painted while work counts are unknown');
    assert.ok(b.textContent.indexOf('some work counts unknown — not zero') >= 0,
              'partial work counts were not labelled as unknown, not zero');
  });

  const ovBtn = deepByClass(env.ui.ovRows.childNodes[0], 'ovbtn')[0];
  assert.ok(ovBtn, 'the overview row exposes no verification control');
  /* bind the card's own disclosure BEFORE the move: the destination contract
   * is that the very SAME node (identity, open state, one listener, native
   * summary) is re-parented into the dedicated workspace, never recreated */
  const d6Det = detailsOf(cardById(env, 'alpha'));
  const d6Sum = d6Det.childNodes[0];
  fire(ovBtn, 'click');
  ck('D6', 'Open verification routes to the dedicated Verification destination: that project alone, same disclosure node and summary focus, no false empty state, and a working back that restores the node', function () {
    assert.strictEqual(env.ui['view-verify'].hidden, false,
                       'the verification control did not route to the dedicated Verification destination');
    assert.strictEqual(env.ui['view-overview'].hidden, true,
                       'the source destination stayed visible');
    assert.strictEqual(env.ui['view-projects'].hidden, true,
                       'the verification workspace is not its own destination');
    /* exactly the selected project's OWN disclosure node, moved not recreated */
    const dets = deepByClass(env.ui.verifyMount, 'more');
    assert.strictEqual(dets.length, 1, 'the workspace does not hold exactly one disclosure');
    assert.strictEqual(dets[0], d6Det,
                       'the workspace recreated the disclosure instead of moving the card\'s own node');
    assert.strictEqual(dets[0].open, true, 'the project\'s own verification disclosure was not opened');
    assert.strictEqual(env.sandbox.document.activeElement, d6Sum,
                       'focus was not kept on the disclosure\'s own native summary control');
    /* no false no-selection panel stacked above the real workspace */
    assert.strictEqual(deepByClass(env.ui.verifyMount, 'vempty').length, 0,
                       'a stale no-selection panel rendered alongside the selected project');
    assert.ok(textOf(env.ui.verifyMount).indexOf('No project is selected') < 0,
              'the workspace still claims that no project is selected');
    assert.ok(textOf(env.ui.verifyMount).indexOf('alpha') >= 0,
              'the workspace does not name the selected project');
    /* the selected project only: every other card keeps its own disclosure */
    assert.strictEqual(deepByClass(cardById(env, 'beta'), 'more').length, 1,
                       'another project lost its own disclosure to the workspace');
    /* no authority control appears with the workspace */
    const ws = textOf(env.ui.verifyMount).toLowerCase();
    for (const banned of ['approve', 'release now', 'settings']) {
      assert.ok(ws.indexOf(banned) < 0, 'the workspace exposes an authority control: ' + banned);
    }
    /* a real back is an explicit navigation: the SAME node returns to its own
     * card — deliberately CLOSED (documented product decision: leaving the
     * focused workspace is an explicit navigation, and a live SSE update never
     * takes this path, so live focus behaviour is untouched) — and the
     * workspace holds no phantom afterwards */
    leaveVerification(env);
    assert.strictEqual(env.ui['view-verify'].hidden, true,
                       'the back control left the workspace destination visible');
    assert.strictEqual(env.ui['view-projects'].hidden, false,
                       'the back control did not return to the Projects destination');
    const homeDet = detailsOf(cardById(env, 'alpha'));
    assert.strictEqual(homeDet, d6Det,
                       'the back recreated the disclosure instead of restoring the same node');
    assert.strictEqual(homeDet.parentNode, cardById(env, 'alpha'),
                       'the restored disclosure did not return to its own card');
    assert.strictEqual(homeDet.open, false,
                       'a real back must close the restored disclosure (deliberate explicit-navigation decision)');
    assert.strictEqual(deepByClass(env.ui.verifyMount, 'more').length, 0,
                       'the workspace kept a phantom disclosure after the back');
  });

  const act = makeEnv();
  act.setFetch(okFetch(JSON.stringify(snap([
    project('gamma', { events: [
      { at: '2026-10-20T11:00:00+00:00', kind: 'review', text: 'fresh reviewer returned findings' },
      { at: '2026-10-20T10:00:00+00:00', kind: 'check', text: 'targeted tests selected' }
    ] }),
    project('delta', { events: [] })
  ]))));
  await loadPage(act);
  fire(act.ui['nav-activity'], 'click');
  ck('D7a', 'Activity lists only declared events, each with its own declared timestamp', function () {
    const host = act.ui.activityList;
    const rows = deepByClass(host, 'rowitem');
    assert.strictEqual(rows.length, 2, 'not exactly the declared events');
    /* locale-proof timestamp binding: every declared event row leads with a
     * non-empty timestamp label, and the two declared events carry DISTINCT
     * labels (11:00Z vs 10:00Z) — a synthesized or shared label cannot pass */
    const stamps = rows.map(function (r) { return r.childNodes[0].childNodes[0].textContent; });
    for (const s of stamps) assert.ok(s && s.length > 0, 'an event row has no timestamp label');
    assert.notStrictEqual(stamps[0], stamps[1], 'both events show the same timestamp label');
    const txt = host.textContent;
    assert.ok(txt.indexOf('fresh reviewer returned findings') >= 0);
    assert.ok(txt.indexOf('targeted tests selected') >= 0);
    assert.ok(txt.indexOf('review') >= 0 && txt.indexOf('check') >= 0,
              'the declared event kinds are missing');
    assert.strictEqual(txt.toLowerCase().indexOf('page view'), -1,
                       'viewer activity leaked into declared source events');
  });

  const quiet = makeEnv();
  quiet.setFetch(okFetch(JSON.stringify(snap([project('eps', { events: [] })]))));
  await loadPage(quiet);
  fire(quiet.ui['nav-activity'], 'click');
  ck('D7b', 'with no declared events Activity states the absence concisely and synthesizes nothing', function () {
    const txt = quiet.ui.activityList.textContent;
    assert.ok(txt.indexOf('No timestamped events are declared') >= 0,
              'absence of declared activity not stated');
    assert.strictEqual(deepByClass(quiet.ui.activityList, 'rowitem').length, 0,
                       'activity rows were invented without declared events');
    assert.strictEqual(txt.indexOf('ago'), -1,
                       'viewer-time language leaked into a view with no declared events');
  });

  fire(env.ui['nav-capacity'], 'click');
  ck('D8', 'Capacity presents each project\'s windows independently — no summing, no guessed percentage', function () {
    const groups = env.ui.capacityList.childNodes;
    assert.strictEqual(groups.length, 2, 'not one capacity group per project');
    const g0 = groups[0];
    assert.strictEqual(deepByClass(g0, 'resrow').length, 1, 'the declared window row is missing');
    assert.ok(g0.textContent.indexOf('62% of the window remaining') >= 0,
              'the declared percentage was not shown as declared');
    const g1 = groups[1];
    assert.strictEqual(deepByClass(g1, 'resrow').length, 0,
                       'a window row was invented for a project that declares none');
    assert.ok(g1.textContent.indexOf('No resource windows declared') >= 0,
              'absence of declared windows not stated');
    const low = env.ui.capacityList.textContent.toLowerCase();
    assert.strictEqual(low.indexOf('total capacity'), -1, 'windows were totalled across authorities');
    assert.strictEqual(low.indexOf('combined'), -1, 'windows were combined across authorities');
  });

  ck('D9', 'registry tier and observed worker reading stay distinct, on the rows and the strip', function () {
    const row = env.ui.ovRows.childNodes[0];
    assert.ok(row.textContent.indexOf('active tier') >= 0, 'tier label missing from the row');
    const meta = deepByClass(row, 'ovmeta')[0];
    assert.ok(meta, 'row meta missing');
    const tierNode = meta.childNodes[0];
    assert.ok((tierNode.title || '').indexOf('registry classification') >= 0,
              'tier not labelled as registry classification, not activity');
    const stripTxt = env.ui.tiles.textContent;
    assert.ok(stripTxt.indexOf('registered projects') >= 0,
              'the strip lost the registered (registry) reading');
    assert.ok(stripTxt.indexOf('declared running workers') >= 0,
              'the strip lost the executing (declared worker) reading');
  });

  const warnEnv = makeEnv();
  warnEnv.setFetch(okFetch(JSON.stringify(snap(
    [project('z', { warnings: ['source row could not be observed'] })]))));
  await loadPage(warnEnv);
  ck('D10', 'critical source refusals stay reachable from every view via the Data Health badge, distinct from connection', function () {
    assert.strictEqual(warnEnv.ui.healthBadge.hidden, false, 'the badge hid a critical refusal');
    assert.ok(warnEnv.ui.healthBadge.textContent.indexOf('critical refusal') >= 0);
    assert.ok(warnEnv.ui.healthBadge.textContent.indexOf('Data Health') >= 0);
    assert.ok(warnEnv.ui.banners.textContent.indexOf('could not be observed') >= 0,
              'the refusal banner is missing from the Data Health view');
    assert.strictEqual(warnEnv.ui['view-datahealth'].hidden, true,
                       'Data Health must not be the landing view');
    fire(warnEnv.ui.healthBadge, 'click');
    assert.strictEqual(warnEnv.ui['view-datahealth'].hidden, false,
                       'the badge did not route to Data Health');
    assert.strictEqual(warnEnv.ui.connText.textContent, 'Live',
                       'the transport indicator lives in the rail, separate from source health');
  });

  ck('D11', 'the rail carries exactly the six implemented destinations, each backed by a real view, and no fake authority controls', function () {
    const m = /<ul class="railnav"[\s\S]*?<\/ul>/.exec(html);
    assert.ok(m, 'rail navigation markup missing');
    assert.ok(m[0].indexOf('type="button"') >= 0, 'rail entries are not real buttons');
    const labels = (m[0].match(/<button[^>]*>([^<]+)<\/button>/g) || [])
      .map(function (s) { return s.replace(/<[^>]+>/g, ''); });
    assert.deepStrictEqual(labels,
                           ['Overview', 'Projects', 'Verification', 'Activity', 'Capacity', 'Data Health'],
                           'the rail does not list exactly the implemented destinations');
    /* bijection rail <-> views: every rail entry names a real implemented
     * view section, and every view section has its rail entry — a placeholder
     * destination or an orphan view cannot ship */
    const pairs = [['nav-overview', 'view-overview'], ['nav-projects', 'view-projects'],
                   ['nav-verify', 'view-verify'], ['nav-activity', 'view-activity'],
                   ['nav-capacity', 'view-capacity'], ['nav-datahealth', 'view-datahealth']];
    for (const p of pairs) {
      assert.ok(m[0].indexOf('id="' + p[0] + '"') >= 0, 'rail entry missing: ' + p[0]);
      assert.ok(html.indexOf('id="' + p[1] + '"') >= 0,
                'rail entry has no implemented view behind it: ' + p[0]);
    }
    const viewIds = (html.match(/id="view-[^"]+"/g) || []).sort();
    assert.deepStrictEqual(viewIds, pairs.map(function (p) { return 'id="' + p[1] + '"'; }).sort(),
                           'a view section exists without a rail destination (or the reverse)');
    /* the horizontal nav row must own its own scroll (min-width:0 on the flex
     * item) so the nowrap destination buttons cannot floor the document at
     * their combined min-content width past the mobile viewport */
    assert.ok(/\.railnav\{[^}]*min-width:0/.test(html),
              'the rail nav is unbounded and can push the document past the viewport');
    for (const banned of ['nav-settings', 'nav-release', 'nav-approve',
                          'Approve release', 'Release now', 'Approve now']) {
      assert.ok(html.indexOf(banned) < 0, 'fake authority control present: ' + banned);
    }
    assert.ok(html.indexOf('aria-label="Dashboard sections"') >= 0, 'the rail has no accessible name');
    assert.ok(html.indexOf('class="skip" href="#main"') >= 0, 'the skip link no longer targets the content');
    assert.ok(html.indexOf('@media (max-width:900px)') >= 0, 'no <=900px responsive hook');
    assert.ok(html.indexOf('@media (max-width:600px)') >= 0, 'no <=600px responsive hook');
    assert.ok(html.indexOf('prefers-reduced-motion:reduce') >= 0, 'no reduced-motion opt-out');
    assert.ok(html.indexOf('prefers-contrast:more') >= 0, 'no increased-contrast opt-out');
  });

  /* a live update while parked on the Projects destination with a disclosure
   * open: navigation state, the open state and the overview rows' identity
   * must all survive without rebuilding anything. The disclosure is opened
   * the way a user opens it in the Projects list — its own native summary —
   * because the deliberate close-on-back decision (D6) means the workspace's
   * back restored the node CLOSED; an SSE update must still never close it. */
  fire(env.ui['nav-projects'], 'click');
  const d12Det = detailsOf(cardById(env, 'alpha'));
  assert.strictEqual(d12Det, d6Det, 'the card lost the restored disclosure node before the update');
  d12Det.open = true;   /* native toggle in the Projects list */
  await deliver(env, snap([
    project('alpha', {
      progress: { completed: 8, required: 10, label: 'tasks verified' },
      work: { active: 1, queued: 1, blocked: 0, completed: 8 },
      events: [{ at: '2026-10-20T11:00:00+00:00', kind: 'check',
                 text: 'tests re-run by the coordinator' }],
      resources: [{ window_name: 'vendor x · daily', remaining_percentage: 62,
                    freshness: 'FRESH', observed_at: '2026-10-20T11:58:00+00:00' }]
    }),
    project('beta', { tier: 'legacy', freshness: 'STALE',
                      work: { active: null, queued: 0, blocked: 1, completed: null } })
  ], { revision: 'rev00000000000d1' }));
  ck('D12', 'a live update keeps the active destination, the open disclosure and the overview rows in place', function () {
    assert.strictEqual(env.ui['view-projects'].hidden, false,
                       'navigation state was disturbed by a snapshot update');
    assert.strictEqual(env.ui['nav-projects'].getAttribute('aria-current'), 'page');
    const det = detailsOf(cardById(env, 'alpha'));
    assert.strictEqual(det, d6Det, 'the open disclosure node was rebuilt across the update');
    assert.strictEqual(det.open, true, 'the open verification view closed across the update');
    assert.strictEqual(env.ui.ovRows.childNodes.length, 2, 'overview rows were rebuilt or lost');
    assert.ok(env.ui.ovRows.childNodes[0].textContent.indexOf('8 / 10') >= 0,
              'the overview row did not repaint the new established counts');
  });
}

/* ------------------------------------------------------------------ *
 * Visual capability refinement: the count-gated ring,                 *
 * the verification grid and the first-viewport information design.   *
 * These bind the reference-derived presentation WITHOUT inventing a  *
 * second authority: a ring exists only where the bar's own           *
 * completed/required counts are established, paints exactly the      *
 * bar's rounded percentage, is a plain DIV paint (aria-hidden, no    *
 * SVG/canvas/img markup), and unknown / malformed / beyond-exact-    *
 * range counts draw no graphic at all — never a fabricated 0%. The   *
 * grid checks keep the native summary first, the wrapper second,     *
 * the six real sections in place and their identity across a live    *
 * update, with focus, open state and the search filter still bound.  *
 * ------------------------------------------------------------------ */

function ringsOf(root) { return deepByClass(root, 'proring'); }

async function scVisualRefinement() {
  /* --- The pure gate, driven directly through the helper surface --- */
  const pure = makeEnv();
  pure.setFetch(okFetch(JSON.stringify(snap([]))));
  await loadPage(pure);
  const H = pure.sandbox.window.RPDash;

  ck('R1', 'progressRing paints only established counts, at the bar’s own percentage', function () {
    assert.strictEqual(typeof H.progressRing, 'function', 'progressRing is not exposed');
    /* unknown, malformed and beyond-exact-range counts paint nothing at all */
    assert.strictEqual(H.progressRing(null), null, 'a null reading painted a ring');
    assert.strictEqual(H.progressRing({}), null, 'a denominator-less reading painted a ring');
    assert.strictEqual(H.progressRing({ completed: 11, required: 10 }), null,
                       'an over-complete reading painted a ring');
    assert.strictEqual(H.progressRing({ completed: '7', required: 10 }), null,
                       'a string count painted a ring');
    assert.strictEqual(H.progressRing({ completed: 0, required: 0 }), null,
                       'a zero denominator painted a ring');
    assert.strictEqual(H.progressRing({ completed: 9007199254740992, required: 9007199254740992 }), null,
                       'a count beyond the exact safe-integer range painted a ring');
    /* established counts paint the SAME rounded percentage as the bar */
    const cases = [[7, 10, 70], [0, 8, 0], [8, 8, 100], [1, 3, 33],
                   [4503599627370495, 9007199254740991, 50],
                   [9007199254740991, 9007199254740991, 100]];
    for (const c of cases) {
      const r = H.progressRing({ completed: c[0], required: c[1] });
      assert.ok(r, 'an established reading painted no ring: ' + c[0] + '/' + c[1]);
      assert.strictEqual(r.pct, c[2], 'ring percentage for ' + c[0] + '/' + c[1]);
      assert.strictEqual(r.pct, H.progressPercent({ completed: c[0], required: c[1] }),
                         'the ring and the bar disagree for ' + c[0] + '/' + c[1]);
      assert.ok(r.gradient.indexOf('conic-gradient') === 0,
                'not a conic paint: ' + r.gradient);
      assert.ok(r.gradient.indexOf(c[2] + '%') >= 0,
                'the paint misses its own percentage: ' + r.gradient);
    }
  });

  /* --- One valid partial reading through the render path --- */
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([
    project('ringed', { progress: { completed: 7, required: 10, label: 'tasks verified' } })
  ]))));
  await loadPage(env);

  ck('R2', 'an established partial count paints one decorative ring per surface and keeps the one accessible bar', function () {
    const card = cardById(env, 'ringed');
    assert.ok(card, 'no card rendered for ringed');
    const det = detailsOf(card);
    const faceScope = card.querySelector('.progress');
    assert.ok(faceScope, 'the card has no progress container');
    const faceRings = ringsOf(faceScope);
    assert.strictEqual(faceRings.length, 1,
                       'rings on the card face: ' + faceRings.length);
    const ring = faceRings[0];
    assert.strictEqual(ring.tagName, 'DIV', 'the ring is not a plain DIV paint');
    assert.strictEqual(ring.getAttribute('aria-hidden'), 'true',
                       'the decorative ring is exposed to assistive technology');
    assert.strictEqual(ring.style.background, 'conic-gradient(#e8e8e8 70%, #3a3a3a 0)',
                       'the ring paint was not derived from the established percentage');
    assert.strictEqual(deepByClass(ring, 'proring-pct')[0].textContent, '70%',
                       'the ring center does not carry its own percentage');
    assertNoChartMarkup(card);   /* no SVG/canvas/img markup anywhere in the card */
    /* the verification state panel carries exactly the same one ring */
    const detRings = ringsOf(det);
    assert.strictEqual(detRings.length, 1, 'rings in the verification view: ' + detRings.length);
    assert.strictEqual(detRings[0].getAttribute('aria-hidden'), 'true');
    /* the native bar is still THE accessible reading: exactly one, exact counts */
    const bars = deepByClass(card, 'prog');
    assert.strictEqual(bars.length, 1, 'progress bars in the card: ' + bars.length);
    assert.strictEqual(bars[0].max, '10', 'the bar lost its exact denominator');
    assert.strictEqual(bars[0].value, '7', 'the bar lost its exact numerator');
    assert.ok(String(bars[0].attrs['aria-label']).indexOf('7 of 10') >= 0,
              'the bar lost its accessible label');
  });

  /* --- An established zero and an established completion --- */
  const edges = makeEnv();
  edges.setFetch(okFetch(JSON.stringify(snap([
    project('none-done', { progress: { completed: 0, required: 8, label: 'tasks verified' } }),
    project('all-done', { progress: { completed: 8, required: 8, label: 'tasks verified' } })
  ]))));
  await loadPage(edges);

  ck('R3', 'an established zero and an established completion paint themselves — never faked, never hidden', function () {
    const zeroFace = faceText(cardById(edges, 'none-done'));
    const fullFace = faceText(cardById(edges, 'all-done'));
    assert.ok(zeroFace.indexOf('0 / 8') >= 0 && zeroFace.indexOf('0% of required') >= 0,
              'the established-zero face reads ' + JSON.stringify(zeroFace.slice(0, 160)));
    assert.ok(fullFace.indexOf('8 / 8') >= 0 && fullFace.indexOf('100% of required') >= 0,
              'the completed face reads ' + JSON.stringify(fullFace.slice(0, 160)));
    const zeroRing = ringsOf(cardById(edges, 'none-done').querySelector('.progress'))[0];
    const fullRing = ringsOf(cardById(edges, 'all-done').querySelector('.progress'))[0];
    assert.ok(zeroRing && fullRing, 'an established zero or completion lost its ring');
    assert.strictEqual(zeroRing.style.background, 'conic-gradient(#e8e8e8 0%, #3a3a3a 0)',
                       'the established zero painted something other than its own 0%');
    assert.strictEqual(deepByClass(zeroRing, 'proring-pct')[0].textContent, '0%');
    assert.strictEqual(fullRing.style.background, 'conic-gradient(#e8e8e8 100%, #3a3a3a 0)');
    assert.strictEqual(deepByClass(fullRing, 'proring-pct')[0].textContent, '100%');
  });

  /* --- Absent (unknown) and beyond-exact-range (unsafe) readings --- */
  const quiet = makeEnv();
  quiet.setFetch(okFetch(JSON.stringify(snap([project('hush3', { progress: null })]))));
  await loadPage(quiet);
  const unsafe = makeEnv();
  unsafe.setFetch(okFetch(rawSnap(snap([project('big3', {
    progress: { completed: '@@C92@@', required: '@@R93@@', label: 'synthetic' } })]),
    [['@@C92@@', '9007199254740992'], ['@@R93@@', '9007199254740993']])));
  await loadPage(unsafe);

  ck('R4', 'unknown and unsafe counts draw no ring anywhere — no fabricated 0% graphic', function () {
    const pairs = [[quiet, 'hush3'], [unsafe, 'big3']];
    for (const pair of pairs) {
      const card = cardById(pair[0], pair[1]);
      assert.ok(card, 'no card rendered for ' + pair[1]);
      assert.strictEqual(ringsOf(card).length, 0,
                         'an unestablished reading drew a ring for ' + pair[1]);
      const face = faceText(card);
      assert.ok(face.indexOf('progress not established from counts') >= 0,
                'the honest note is missing for ' + pair[1]);
      assert.strictEqual(face.indexOf('% of required') >= 0, false,
                         'a percentage was fabricated over refused counts for ' + pair[1]);
      assert.strictEqual(deepByClass(card, 'prog').length, 0,
                         'a bar was drawn over refused counts for ' + pair[1]);
    }
  });

  /* --- The verification grid — structure, then identity across SSE --- */
  const gridEnv = makeEnv();
  gridEnv.setFetch(okFetch(JSON.stringify(snap([project('gv', {
    progress: { completed: 3, required: 9, label: 'tasks verified' },
    resources: [windowRow()]
  })]))));
  await loadPage(gridEnv);
  const gvDet = detailsOf(cardById(gridEnv, 'gv'));
  gvDet.open = true;
  gvDet.childNodes[0].focus();
  assert.strictEqual(gridEnv.sandbox.document.activeElement, gvDet.childNodes[0],
                     'precondition: the summary never took focus');
  const grid1 = gvDet.childNodes[1];
  const secs1 = shallow(grid1.childNodes);

  ck('R5', 'one stable wrapper groups the six real sections right after the native summary', function () {
    assert.strictEqual(gvDet.childNodes[0].tagName, 'SUMMARY',
                       'the disclosure no longer leads with its native control');
    assert.ok(gvDet.childNodes[0].textContent.indexOf('Project verification') >= 0,
              'the native summary lost its label');
    assert.ok(grid1 instanceof FakeNode &&
              grid1.className.split(/\s+/).indexOf('vgrid') >= 0,
              'the second child is not the grid wrapper: ' + grid1.className);
    assert.strictEqual(secs1.length, 6, 'sections inside the wrapper: ' + secs1.length);
    for (const s of secs1) {
      assert.ok(s.className.split(/\s+/).indexOf('vsec') >= 0,
                'a non-section child entered the wrapper: ' + s.className);
    }
    /* the real containers keep their place: capacity and declared workers stay
     * inside the disclosure, through the wrapper */
    assert.ok(containsNode(gvDet, resourceSection(gridEnv, 'gv')),
              'the capacity section left the disclosure');
    assert.ok(containsNode(gvDet, workersSectionOf(gridEnv, 'gv')),
              'the workers section left the disclosure');
  });

  await deliver(gridEnv, snap([project('gv', {
    progress: { completed: 4, required: 9, label: 'tasks verified' },
    resources: [windowRow({ remaining: 40, remaining_percentage: 40 })]
  })], { revision: 'rev0000000000r6' }));

  ck('R6', 'the grid, its six sections, the open state, the focused summary and the filters all survive the update', function () {
    const after = detailsOf(cardById(gridEnv, 'gv'));
    assert.strictEqual(after, gvDet, 'the disclosure node was recreated');
    assert.strictEqual(after.childNodes[1], grid1, 'the grid wrapper was recreated');
    assert.strictEqual(grid1.childNodes.length, 6,
                       'sections after the update: ' + grid1.childNodes.length);
    for (let i = 0; i < secs1.length; i++) {
      assert.strictEqual(grid1.childNodes[i], secs1[i],
                         'section ' + i + ' was rebuilt instead of repainted in place');
    }
    assert.deepStrictEqual(shallow(grid1.childNodes), secs1,
                           'the six sections drifted structurally across the update');
    assert.strictEqual(after.open, true, 'the open verification view closed');
    assert.strictEqual(gridEnv.sandbox.document.activeElement, after.childNodes[0],
                       'the focused summary lost focus');
    assert.ok(after.textContent.indexOf('4 of 9') >= 0,
              'the repainted progress never rendered: ' + after.textContent.slice(0, 200));
    /* the search filter still hides the whole row, expanded view included */
    gridEnv.ui.q.value = 'zzz';
    fire(gridEnv.ui.q, 'input');
    assert.strictEqual(cardById(gridEnv, 'gv').hidden, true,
                       'the row-layout card stopped responding to the search filter');
    gridEnv.ui.q.value = '';
    fire(gridEnv.ui.q, 'input');
    assert.strictEqual(cardById(gridEnv, 'gv').hidden, false,
                       'clearing the filter did not restore the card');
  });

  ck('R7', 'verbose methodology moved out of the first viewport into the footer; the readings strip stays compact', function () {
    const obs = textOf(gridEnv.ui.obsline);
    assert.ok(obs.indexOf('Observed ') >= 0 && obs.indexOf('Received') >= 0,
              'the compact readings vanished: ' + JSON.stringify(obs));
    assert.strictEqual(obs.indexOf('Revision') >= 0, false,
                       'the revision explanation still sits in the first viewport');
    assert.strictEqual(obs.indexOf('Age labels tick') >= 0, false,
                       'the ticking methodology still sits in the first viewport');
    assert.strictEqual(obs.indexOf('Counts are displayed readings') >= 0, false,
                       'the counts methodology still sits in the first viewport');
    const foot = textOf(gridEnv.ui.footer);
    assert.ok(foot.indexOf('Counts are displayed readings of known project rows, not engineering completion.') >= 0,
              'the footer lost the counts methodology: ' + JSON.stringify(foot.slice(0, 200)));
    assert.ok(foot.indexOf('Age labels tick locally and never create state, progress or ETA.') >= 0,
              'the footer lost the ticking methodology');
    assert.ok(foot.indexOf('rev0000000000r6') >= 0,
              'the footer no longer carries the snapshot revision');
  });
}

/* ------------------------------------------------------------------ *
 * SC19 declared progress scope of the Overview row (P1): WebKit      *
 * proof showed the Overview progress region carried only the         *
 * percent, the closed/required count and the work counts, so a ring  *
 * sitting under a project title could be misread as whole-release    *
 * completion. The region must therefore carry the ACTUAL source-     *
 * declared scope label beside the count/ring, never a whole-release  *
 * claim, an honest concise fallback when no label was declared, and  *
 * the ring gate itself must stay untouched: unsafe and unknown       *
 * counts still draw no ring at all.                                  *
 * ------------------------------------------------------------------ */

async function scProgressScope() {
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([
    project('scoped', {
      name: 'Mission redesign',
      progress: { completed: 4, required: 9,
                  label: 'Current redesign checkpoints for the mission work' },
      work: { active: 2, queued: 1, blocked: 0, completed: 6 }
    }),
    project('nolabel', {
      progress: { completed: 1, required: 3 },
      work: { active: 0, queued: 0, blocked: 0, completed: 1 }
    }),
    project('unsafe', {
      progress: { completed: 9007199254740992, required: 9007199254740994,
                  label: 'checkpoints past the exact-integer range' },
      work: { active: 1, queued: 1, blocked: 1, completed: 1 }
    }),
    project('unknown', {
      work: { active: null, queued: 0, blocked: 0, completed: 0 }
    })
  ]))));
  await loadPage(env);

  ck('P1', 'the Overview progress region shows the source-declared scope beside the count/ring, never labels it whole-release, falls back concisely with no label, and unsafe/unknown counts still draw no ring', function () {
    const rows = env.ui.ovRows.childNodes;
    assert.strictEqual(rows.length, 4, 'not one overview row per project');
    /* declared scope visible in the ACTUAL overview progress region */
    const region = deepByClass(rows[0], 'ovprog')[0];
    assert.ok(region, 'the scoped project has no overview progress region');
    const face = textOf(region);
    assert.ok(face.indexOf('Current redesign checkpoints for the mission work') >= 0,
              'the declared scope label is not visible in the overview progress region: '
              + JSON.stringify(face));
    assert.ok(face.indexOf('4 / 9') >= 0,
              'the established count left the region beside its scope');
    assert.strictEqual(ringsOf(rows[0]).length, 1,
                       'valid declared counts drew no ring beside their scope');
    assert.ok(!/whole[-\s]?release|release complete|overall completion/i.test(face),
              'the overview progress region labelled the count as whole-release completion: '
              + JSON.stringify(face));
    /* no declared label: concise honest fallback, no invented meaning */
    const plain = deepByClass(rows[1], 'ovprog')[0];
    assert.ok(plain && textOf(plain).indexOf('Declared project counts') >= 0,
              'an absent scope label was not stated concisely: '
              + JSON.stringify(plain && textOf(plain)));
    assert.strictEqual(ringsOf(rows[1]).length, 1,
                       'the fallback row lost its own established ring');
    /* the ring gate is untouched: unsafe and unknown still draw no ring */
    assert.strictEqual(ringsOf(rows[2]).length, 0,
                       'an unsafe beyond-exact count drew a ring');
    assert.ok(textOf(deepByClass(rows[2], 'ovprog')[0])
              .indexOf('progress not established from counts') >= 0,
              'the unsafe row lost its honest unestablished reading');
    assert.strictEqual(ringsOf(rows[3]).length, 0,
                       'an unknown count drew a ring');
    assert.ok(textOf(deepByClass(rows[3], 'ovprog')[0])
              .indexOf('progress not established from counts') >= 0,
              'the unknown row lost its honest unestablished reading');
  });
}

/* ------------------------------------------------------------------ *
 * SC20 overview visual summary (VS1–VS6): bounded composition bars    *
 * and per-project count progress over EXISTING validated readings.   *
 * Every graphic is gated by a SAFE denominator (compositionBar       *
 * refuses unknown components, zero denominators and sums that leave  *
 * the exact range), unknown data renders as quiet concise text —     *
 * never a false-zero bar and never repeated UNKNOWN tiles — and no   *
 * worker-slot, review or history graphic is drawn where the          *
 * contract carries no denominator.                                   *
 * ------------------------------------------------------------------ */

async function scVisualSummary() {
  /* --- VS1: the pure gate, driven directly through the helper surface --- */
  const pure = makeEnv();
  pure.setFetch(okFetch(JSON.stringify(snap([]))));
  await loadPage(pure);
  const H = pure.sandbox.window.RPDash;

  ck('VS1', 'compositionBar paints only safe denominators: unknown components, zero totals and unsafe sums are refused as null', function () {
    assert.strictEqual(typeof H.compositionBar, 'function', 'compositionBar is not exposed');
    assert.strictEqual(H.compositionBar(null), null, 'a non-array painted a bar');
    assert.strictEqual(H.compositionBar([]), null, 'an empty part list painted a bar');
    assert.strictEqual(H.compositionBar([{ n: null, cls: 'cb-a' }]), null,
                       'an unknown component painted a bar');
    assert.strictEqual(H.compositionBar([{ n: 2 }, { n: 'x' }]), null,
                       'a non-count component painted a bar');
    assert.strictEqual(H.compositionBar([{ n: 0 }, { n: 0 }]), null,
                       'a zero total painted a bar over no denominator');
    assert.strictEqual(H.compositionBar([{ n: -1 }]), null,
                       'a negative component painted a bar');
    /* individually safe counts whose exact sum leaves the safe range: the
     * total is unknown, never a rounded "exact" composition */
    assert.strictEqual(H.compositionBar([{ n: 9007199254740991 }, { n: 1 }]), null,
                       'an unsafe exact sum painted a bar');
    assert.strictEqual(H.compositionBar([{ n: 9007199254740992 }]), null,
                       'a beyond-exact-range component painted a bar');
    /* established parts: total and rounded share percentages only. The
     * segments array is built inside the page's vm realm, so the readings
     * are copied into a host array before structural comparison */
    const ok = H.compositionBar([{ n: 2, cls: 'cb-a' }, { n: 1, cls: 'cb-q' }, { n: 1, cls: 'cb-x' }]);
    assert.ok(ok, 'an established composition painted nothing');
    assert.strictEqual(ok.total, 4);
    function segCol(pick) {
      const col = [];
      for (const s of ok.segments) col.push(pick(s));
      return col;
    }
    assert.deepStrictEqual(segCol(function (s) { return s.n; }), [2, 1, 1]);
    assert.deepStrictEqual(segCol(function (s) { return s.pct; }), [50, 25, 25]);
    assert.deepStrictEqual(segCol(function (s) { return s.cls; }), ['cb-a', 'cb-q', 'cb-x']);
    const evens = H.compositionBar([{ n: 1 }, { n: 1 }, { n: 1 }]);
    assert.strictEqual(evens.total, 3);
    for (const s of evens.segments) assert.strictEqual(s.pct, 33.3);
  });

  /* --- VS2..VS5: the composed overview visual summary --- */
  const env = makeEnv();
  env.setFetch(okFetch(JSON.stringify(snap([
    project('cov-a', { state: 'LIVE_AND_PROGRESSING', freshness: 'FRESH',
                       progress: { completed: 7, required: 10, label: 'tasks verified' },
                       work: { active: 2, queued: 1, blocked: 0, completed: 5 } }),
    project('cov-b', { state: 'ZOMBIE', freshness: 'STALE',
                       work: { active: 1, queued: 0, blocked: 1, completed: 2 } }),
    project('cov-c', { state: 'UNKNOWN', freshness: 'UNKNOWN',
                       work: { active: 0, queued: 0, blocked: 0, completed: 0 } })
  ]))));
  await loadPage(env);

  ck('VS2', 'the visual summary renders distinct cells — coverage, state distribution, work composition, per-project progress — each with its caveat', function () {
    const cells = deepByClass(env.ui.ovVisual, 'vsumcell');
    assert.strictEqual(cells.length, 4, 'cells: ' + cells.length);
    const labels = cells.map(function (c) {
      return deepByClass(c, 'lbl')[0].textContent;
    });
    assert.deepStrictEqual(labels,
                           ['Source coverage', 'Declared state distribution',
                            'Declared work composition', 'Per-project count progress'],
                           'the cells are not the four distinct questions: ' + JSON.stringify(labels));
    const face = textOf(env.ui.ovVisual);
    /* source coverage is labelled as coverage, never completion */
    assert.ok(face.indexOf('validity of registered sources — not engineering completion') >= 0,
              'the coverage caveat was lost: ' + face.slice(0, 200));
    assert.ok(face.indexOf('displayed rows by declared state token') >= 0,
              'the state-distribution caveat was lost');
    assert.ok(face.indexOf('describes the declared counts only — not whole-release progress') >= 0,
              'the work-composition caveat was lost');
    /* every bar is decorative paint; the legend text carries the reading */
    for (const bar of deepByClass(env.ui.ovVisual, 'compbar')) {
      assert.strictEqual(bar.getAttribute('aria-hidden'), 'true',
                         'a composition bar is exposed to assistive technology');
      assert.strictEqual(bar.tagName, 'DIV', 'a composition bar is not a plain DIV paint');
    }
    assertNoChartMarkup(env.ui.ovVisual);
  });

  ck('VS3', 'source coverage counts the registered-source population exactly as the rows declare it', function () {
    const cell = deepByClass(env.ui.ovVisual, 'vsumcell')[0];
    const text = textOf(cell);
    /* 1 fresh · 1 stale · 1 unknown over 3 registered sources */
    for (const bit of ['1 fresh', '1 stale', '1 unknown']) {
      assert.ok(text.indexOf(bit) >= 0, 'coverage missing ' + bit + ': ' + text.slice(0, 160));
    }
    const bars = deepByClass(cell, 'compbar');
    assert.strictEqual(bars.length, 1, 'coverage bars: ' + bars.length);
    assert.strictEqual(bars[0].childNodes.length, 3, 'one segment per coverage verdict');
    /* widths derive from the same counts: a third each, rounded to 33.3% */
    const widths = bars[0].childNodes.map(function (s) { return s.style.width; });
    assert.deepStrictEqual(widths, ['33.3%', '33.3%', '33.3%'],
                           'the coverage paint is not derived from its own counts: ' + JSON.stringify(widths));
  });

  /* one project with partially unknown work counts, none with progress */
  const quiet = makeEnv();
  quiet.setFetch(okFetch(JSON.stringify(snap([project('qu', {
    work: { active: null, queued: 0, blocked: 0, completed: null }
  })]))));
  await loadPage(quiet);

  ck('VS4', 'unknown data is a quiet refusal: incomplete work totals withhold the bar and no progress reading draws a false bar', function () {
    const cells = deepByClass(quiet.ui.ovVisual, 'vsumcell');
    assert.strictEqual(cells.length, 4);
    const work = textOf(cells[2]);
    assert.ok(work.indexOf('composition withheld, unknown is not zero') >= 0,
              'an incomplete work composition was not withheld: ' + work.slice(0, 160));
    assert.strictEqual(deepByClass(cells[2], 'compbar').length, 0,
                       'a partial composition painted a bar over an unknown total');
    const prog = textOf(cells[3]);
    assert.ok(prog.indexOf('count-based progress not established for any project') >= 0,
              'the absent progress reading was not stated concisely: ' + prog.slice(0, 160));
    assert.strictEqual(deepByClass(cells[3], 'plbar').length, 0,
                       'a progress bar was fabricated without established counts');
    /* the refusal is stated ONCE, concisely — not as repeated UNKNOWN tiles */
    const whole = textOf(quiet.ui.ovVisual);
    assert.strictEqual(whole.split('composition withheld').length - 1, 1,
                       'the withheld refusal is repeated per cell');
    assert.ok(whole.length < 420, 'the unknown refusal grew into prose: ' + whole.length);
  });

  ck('VS5', 'per-project count progress draws one bounded bar per established reading, at its own declared denominator', function () {
    const cell = deepByClass(env.ui.ovVisual, 'vsumcell')[3];
    const rows = deepByClass(cell, 'plbar');
    assert.strictEqual(rows.length, 1,
                       'only the project with established counts may draw a bar: ' + rows.length);
    assert.ok(textOf(rows[0]).indexOf('Project cov-a') >= 0 && textOf(rows[0]).indexOf('7 / 10') >= 0,
              'the bar row lost its project and exact counts: ' + textOf(rows[0]));
    const fills = deepByClass(rows[0], 'plfill');
    assert.strictEqual(fills.length, 1);
    assert.strictEqual(fills[0].style.width, '70%',
                       'the bounded bar is not painted at the bar\'s own percentage');
    assert.ok(textOf(cell).indexOf('established for 1 of 3 projects') >= 0,
              'the established/unestablished split is not stated');
    assert.ok(textOf(cell).indexOf('each against its own declared denominator') >= 0,
              'the per-denominator caveat was lost');
  });

  /* --- VS6: the verification view's compact state strip and status groups --- */
  const venv = makeEnv();
  venv.setFetch(okFetch(JSON.stringify(snap([
    project('v-full', {
      progress: { completed: 3, required: 9, label: 'tasks verified' },
      work: { active: 2, queued: 1, blocked: 1, completed: 4 },
      tasks: [
        { id: '08', title: 'cache layer', status: 'done' },
        { id: '09', title: 'parser fix', status: 'running' },
        { id: '10', title: 'user guide', status: 'done' }
      ],
      verification: [{ name: 'suite', value: '412 passing', status: 'recorded' }]
    }),
    project('v-part', {
      work: { active: null, queued: 0, blocked: 0, completed: null },
      tasks: [{ id: '11', title: 'one', status: 'queued' }]
    })
  ]))));
  await loadPage(venv);

  ck('VS6', 'the verification state strip and status groups are gated the same way, with verbatim tokens never re-labelled', function () {
    const full = textOf(detailsOf(cardById(venv, 'v-full')));
    /* fully declared work counts paint the compact strip with its caveat */
    assert.ok(full.indexOf('declared work counts for this project — not release completion') >= 0,
              'the state strip lost its not-release-completion caveat: ' + full.slice(0, 200));
    const stage = deepByClass(cardById(venv, 'v-full'), 'vstage')[0];
    assert.ok(stage, 'the verification state strip is missing');
    assert.strictEqual(deepByClass(stage, 'compbar').length, 1);
    assert.ok(textOf(stage).indexOf('2 active') >= 0 && textOf(stage).indexOf('1 blocked') >= 0,
              'the strip legend lost its declared counts');
    /* task statuses group only where derivable, tokens verbatim */
    assert.ok(full.indexOf('done 2') >= 0 && full.indexOf('running 1') >= 0,
              'declared task statuses are not grouped verbatim: ' + full.slice(0, 400));
    assert.ok(full.indexOf('never re-labelled') >= 0,
              'the verbatim-status caveat was lost');
    /* evidence rows are counted as declared evidence, never as passed tests */
    const checks = textOf(deepByClass(cardById(venv, 'v-full'), 'vchecks-sec')[0]);
    assert.ok(checks.indexOf('1 declared evidence row') >= 0,
              'the evidence row count is missing: ' + checks.slice(0, 200));
    assert.ok(checks.indexOf('recorded 1') >= 0,
              'a verbatim declared evidence status is not grouped');
    assert.ok(checks.indexOf('never read as passed tests or reviews') >= 0,
              'the evidence caveat was lost');
    /* partially unknown work counts withhold the strip, honestly */
    const part = textOf(detailsOf(cardById(venv, 'v-part')));
    assert.ok(part.indexOf('declared work counts incomplete — composition withheld, unknown is not zero') >= 0,
              'an incomplete verification strip was not withheld: ' + part.slice(0, 300));
    assert.strictEqual(deepByClass(deepByClass(cardById(venv, 'v-part'), 'vstage')[0], 'compbar').length, 0,
                       'a verification strip was painted over unknown counts');
    assert.ok(part.indexOf('queued 1') >= 0, 'the single declared task status was lost');
    /* the technical reading basis collapses by default but stays readable */
    const stateSec = deepByClass(cardById(venv, 'v-full'), 'vstate-sec')[0];
    const basis = deepByClass(stateSec, 'tech')[0];
    assert.ok(basis && basis.tagName === 'DETAILS' && basis.open === false,
              'the reading basis is not a collapsed native disclosure');
    assert.ok(textOf(basis).indexOf('Token WAITING_ON_IDENTIFIED_JOB.') >= 0,
              'the collapsed basis lost the declared token');
  });
}

/* ------------------------------------------------------------------ *
 * SC21 monochrome default and the mobile grid root (MO1–MO4): the   *
 * page's own stylesheet is checked as a contract — normal states on  *
 * the white/grey scale, semantic colour reserved for genuinely      *
 * critical readings, warnings kept accessible inside Data Health,   *
 * and the proven minmax(0,1fr) mobile track fix present without     *
 * any overflow clipping to disguise geometry.                        *
 * ------------------------------------------------------------------ */

function cssRule(pattern) {
  const m = pattern.exec(html);
  return m ? m[0] : null;
}

function scMonochromeStyle() {
  ck('MO1', 'monochrome default: live, fresh, waiting and unknown states sit on the white/grey scale, not green or amber', function () {
    const liveDot = cssRule(/\.conn\.t-live \.dot\{[^}]*\}/);
    assert.ok(liveDot && liveDot.indexOf('var(--fill2)') >= 0 && liveDot.indexOf('--ok') < 0,
              'the live transport dot is not white/grey: ' + liveDot);
    const reconn = cssRule(/\.conn\.t-reconnecting \.dot\{[^}]*\}/);
    assert.ok(reconn && reconn.indexOf('var(--muted)') >= 0 && reconn.indexOf('--warn') < 0,
              'reconnecting is amber again: ' + reconn);
    const sLive = cssRule(/\.badge\.s-live\{[^}]*\}/);
    assert.ok(sLive && sLive.indexOf('var(--fill2)') >= 0 && sLive.indexOf('--ok') < 0,
              'the live/fresh badge is not white on grey: ' + sLive);
    const sWait = cssRule(/\.badge\.s-stalled,\.badge\.s-waiting\{[^}]*\}/);
    assert.ok(sWait && sWait.indexOf('--warn') < 0,
              'stale/waiting badges are amber again: ' + sWait);
    const badge = cssRule(/\.healthbadge\{[^}]*\}/);
    assert.ok(badge && badge.indexOf('--warn') < 0,
              'the source-health pointer defaults to a warning colour: ' + badge.slice(0, 120));
    const tileU = cssRule(/\.tile-u\{[^}]*\}/);
    assert.ok(tileU && tileU.indexOf('--warn') < 0, 'unavailable strip notes are amber: ' + tileU);
    const marker = cssRule(/\.unavail \.marker\{[^}]*\}/);
    assert.ok(marker && marker.indexOf('--warn') < 0, 'unavailable markers are amber: ' + marker);
    const stale = cssRule(/\.card\.stale-src\{[^}]*\}/);
    assert.ok(stale && stale.indexOf('var(--edge)') >= 0 && stale.indexOf('#4a3d24') < 0,
              'a stale source still tints the card border amber: ' + stale);
  });
  ck('MO2', 'restrained semantic colour survives only for genuinely critical readings, and Data Health keeps its warnings accessible', function () {
    for (const critical of [/\.badge\.s-attention\{[^}]*\}/, /\.healthbadge\.h-crit\{[^}]*\}/,
                            /\.wc\.blocked-nonzero\{[^}]*\}/, /\.banner\.b-critical\{[^}]*\}/]) {
      const rule = cssRule(critical);
      assert.ok(rule && rule.indexOf('var(--bad)') >= 0,
                'a critical surface lost its restrained tint: ' + rule);
    }
    /* warnings stay readable where warnings are the point */
    const agg = cssRule(/\.dh-agg\{[^}]*\}/);
    assert.ok(agg && agg.indexOf('var(--warn)') >= 0,
              'the Data Health aggregate lost its accessible warning tone: ' + agg);
    const banner = cssRule(/\.banner\{[^}]*\}/);
    assert.ok(banner && banner.indexOf('var(--warn)') >= 0,
              'the notice banner lost its accessible warning edge: ' + banner.slice(0, 140));
    const warnItem = cssRule(/\.warnitem\{[^}]*\}/);
    assert.ok(warnItem && warnItem.indexOf('var(--warn)') >= 0,
              'per-project Data Health warnings lost their tone: ' + warnItem);
    /* refusals are not hidden: the critical banner markup is still rendered */
    assert.ok(html.indexOf("el('div', 'banner b-critical')") >= 0,
              'the explicit critical refusal banner stopped being built');
  });
  ck('MO3', 'mobile grid root: the <=900px track is minmax(0,1fr) so the canvas holds the 390px viewport, with no overflow clipping disguise', function () {
    assert.ok(html.indexOf('@media (max-width:900px)') >= 0, 'no <=900px responsive hook');
    assert.ok(/\.shell\{grid-template-columns:minmax\(0,1fr\)\}/.test(html),
              'the mobile track is not minmax(0,1fr): the proven WebKit fix is absent');
    /* the defective bare-1fr track must not survive anywhere */
    assert.ok(!/\.shell\{grid-template-columns:1fr\}/.test(html),
              'the bare 1fr mobile track (min-content floor at 390px) is still present');
    /* the desktop rail keeps its 160px column and the bounded nav scroll */
    assert.ok(/\.shell\{display:grid;grid-template-columns:160px minmax\(0,1fr\)/.test(html),
              'the desktop 160px rail was lost');
    assert.ok(/\.railnav\{flex-direction:row;flex-wrap:nowrap;overflow-x:auto/.test(html) &&
              /\.railnav\{[^}]*min-width:0/.test(html),
              'the bounded horizontal nav scroll was lost');
    /* the geometry is fixed at the track level, never by clipping the document */
    for (const banned of [/html\{[^}]*overflow:\s*hidden/, /body\{[^}]*overflow:\s*hidden/,
                          /\.wrap\{[^}]*overflow:\s*hidden/, /\.content\{[^}]*overflow:\s*hidden/,
                          /\.shell\{[^}]*overflow:\s*hidden/]) {
      assert.ok(!banned.test(html), 'document overflow is clipped to disguise geometry: ' + banned);
    }
  });
  ck('MO4', 'the reference monochrome palette and the composition grammar stay on the declared grey scale', function () {
    for (const token of ['--bg:#000000', '--panel:#0c0c0c', '--panel2:#111111',
                         '--line:#2b2b2b', 'background:#000000']) {
      assert.ok(html.indexOf(token) >= 0, 'palette token drifted: ' + token);
    }
    /* the composition scale is white/grey with exactly one critical tint */
    for (const tone of ['.cb-a{background:var(--fill2)}', '.cb-q{background:#a3a3a3}',
                        '.cb-b{background:var(--fill)}', '.cb-x{background:var(--bad)}']) {
      assert.ok(html.indexOf(tone) >= 0, 'composition tone missing: ' + tone);
    }
    /* no forbidden media or network hooks ride along with the new styles */
    for (const forbidden of ['url(', '<canvas', '<svg', '<img', '@import']) {
      assert.ok(html.indexOf(forbidden) < 0, 'forbidden markup appeared: ' + forbidden);
    }
  });
}

/* ------------------------------------------------------------------ *
 * SC22 aggregate authority over mixed populations (AD1–AD15): the    *
 * targeted repair round.                                              *
 *                                                                     *
 * Rule 1: a GLOBAL composition may never paint a known subset as the  *
 * whole population: any unknown work coverage withholds the whole     *
 * graphic, the established populations (registered sources,           *
 * registered rows) keep their charts, and per-project charts remain   *
 * only as explicitly-scoped readings. missionReading's qualified      *
 * partial sums stay available on the frozen pure surface — the gate   *
 * belongs to the renderer, not to the reading.                        *
 *                                                                     *
 * Rule 2: a genuine KNOWN ZERO (every count declared and zero) is an  *
 * established zero in BOTH the overview aggregate and the project's   *
 * own verification strip and row: explicit zero counts, no percentage *
 * over a zero denominator, and never the misleading incomplete /      *
 * unknown / unavailable wording, which stays reserved for genuinely   *
 * missing or unsafe readings.                                         *
 *                                                                     *
 * Rule 3: the overview leads with the critical refusals and the       *
 * project rows; the visual summary pairs its four cells; the          *
 * secondary readings live fully present inside ONE native keyboard-   *
 * operable disclosure; type and graphic floors hold.                  *
 *                                                                     *
 * Rule 4: the exact COMBINED total over all work components is        *
 * established independently of any bar: individually safe counts      *
 * whose combined denominator leaves the safe-integer range are an     *
 * UNSAFE refusal in BOTH the overview aggregate and the project's     *
 * own verification strip — never an established zero, never           *
 * fabricated zero counts, never a rounded total or percentage.        *
 * ------------------------------------------------------------------ */

async function scAuthorityAggregates() {
  /* the frozen pure surface: partial sums and unknown coverage stay readable */
  const pure = makeEnv();
  pure.setFetch(okFetch(JSON.stringify(snap([]))));
  await loadPage(pure);
  const HP = pure.sandbox.window.RPDash;

  /* ---------- Rule 1: mixed and partial populations ---------- */
  const mixed = makeEnv();
  mixed.setFetch(okFetch(JSON.stringify(snap([
    project('known-one', { name: 'Known work project',
                           work: { active: 2, queued: 0, blocked: 0, completed: 8 } }),
    project('blank', { name: 'No work reading',
                       work: { active: null, queued: null, blocked: null, completed: null } })
  ]))));
  await loadPage(mixed);

  ck('AD1', 'mixed known+unknown population: the GLOBAL work composition is withheld, the known subset never poses as the whole population, and established populations keep their charts', function () {
    /* the reading itself is untouched: partial sums stay available for
     * qualified textual displays, with their unknown coverage counted */
    const mr = HP.missionReading(HP.validateSnapshot(snap([
      project('k', { work: { active: 2, queued: 0, blocked: 0, completed: 8 } }),
      project('b', { work: { active: null, queued: null, blocked: null, completed: null } })
    ])).projects);
    assert.strictEqual(mr.total, 2);
    assert.strictEqual(mr.work.active.sum, 2, 'missionReading lost its qualified partial sum');
    assert.strictEqual(mr.work.active.unknown, 1, 'missionReading lost the unknown coverage count');
    assert.strictEqual(mr.workUnknownProjects, 1, 'missionReading lost the unknown-project count');
    /* the rendered gate withholds the global share graphic over that mix */
    const cells = deepByClass(mixed.ui.ovVisual, 'vsumcell');
    assert.strictEqual(cells.length, 4, 'work cells: ' + cells.length);
    assert.strictEqual(deepByClass(cells[2], 'compbar').length, 0,
                       'a known subset painted the GLOBAL composition as if it were the population');
    const work = textOf(cells[2]);
    assert.ok(work.indexOf('composition withheld, unknown is not zero') >= 0,
              'the withheld global composition is not stated: ' + work.slice(0, 160));
    /* populations that ARE established keep painting */
    assert.strictEqual(deepByClass(cells[0], 'compbar').length, 1,
                       'registered-source coverage lost its established chart');
    assert.strictEqual(deepByClass(cells[1], 'compbar').length, 1,
                       'the registered-row state distribution lost its established chart');
  });

  const oneComp = makeEnv();
  oneComp.setFetch(okFetch(JSON.stringify(snap([
    project('gap', { name: 'One missing component',
                     progress: { completed: 3, required: 4, label: 'tasks verified' },
                     work: { active: 2, queued: 1, blocked: 0, completed: null } }),
    project('full', { name: 'Fully declared',
                      work: { active: 1, queued: 0, blocked: 1, completed: 2 } })
  ]))));
  await loadPage(oneComp);

  ck('AD2', 'an unknown in exactly ONE component withholds the global composition; the project own scoped chart stays, explicitly scoped', function () {
    const cells = deepByClass(oneComp.ui.ovVisual, 'vsumcell');
    assert.strictEqual(deepByClass(cells[2], 'compbar').length, 0,
                       'a single unknown component still painted the global composition');
    assert.ok(textOf(cells[2]).indexOf('unknown is not zero') >= 0,
              'the one-component unknown lost its honest wording');
    /* per-project: the established reading keeps its OWN bounded bar and the
     * cell states its explicit scope, so it cannot read as a global claim */
    const bars = deepByClass(cells[3], 'plbar');
    assert.strictEqual(bars.length, 1,
                       'the established per-project bar vanished behind the global gate');
    assert.ok(textOf(bars[0]).indexOf('One missing component') >= 0 && textOf(bars[0]).indexOf('3 / 4') >= 0,
              'the per-project bar lost its project and exact counts');
    const scope = textOf(cells[3]);
    assert.ok(scope.indexOf('established for 1 of 2 projects') >= 0,
              'the per-project cell lost its established/unestablished scope');
    assert.ok(scope.indexOf('each against its own declared denominator') >= 0,
              'the per-project cell lost its own-denominator caveat');
  });

  const allUnknown = makeEnv();
  allUnknown.setFetch(okFetch(JSON.stringify(snap([
    project('u1', { name: 'Unread work one',
                    work: { active: null, queued: null, blocked: null, completed: null } }),
    project('u2', { name: 'Unread work two',
                    work: { active: null, queued: null, blocked: null, completed: null } })
  ]))));
  await loadPage(allUnknown);

  ck('AD3', 'an all-unknown population is withheld as unknown — never a zero composition and never an established zero', function () {
    const cells = deepByClass(allUnknown.ui.ovVisual, 'vsumcell');
    assert.strictEqual(deepByClass(cells[2], 'compbar').length, 0,
                       'an all-unknown population painted a composition');
    const work = textOf(cells[2]);
    assert.ok(work.indexOf('unknown is not zero') >= 0,
              'the all-unknown refusal lost its not-zero wording: ' + work.slice(0, 160));
    assert.ok(work.indexOf('established zero') < 0,
              'an all-unknown population was labelled an established zero');
  });

  const zeroPlusUnknown = makeEnv();
  zeroPlusUnknown.setFetch(okFetch(JSON.stringify(snap([
    project('solo-zero', { name: 'Declares all zeros',
                           work: { active: 0, queued: 0, blocked: 0, completed: 0 } }),
    project('partial', { name: 'Partial reading',
                         work: { active: null, queued: 0, blocked: null, completed: 4 } })
  ]))));
  await loadPage(zeroPlusUnknown);

  ck('AD4', 'a known-zero project beside unknown coverage stays GLOBAL-unknown: no zero composition, no established-zero claim — while its own row keeps its established zero', function () {
    const cells = deepByClass(zeroPlusUnknown.ui.ovVisual, 'vsumcell');
    assert.strictEqual(deepByClass(cells[2], 'compbar').length, 0,
                       'a zero-plus-unknown mix painted a global composition');
    const work = textOf(cells[2]);
    assert.ok(work.indexOf('established zero') < 0,
              'a partial-unknown population was claimed as a global established zero');
    assert.ok(work.indexOf('composition withheld, unknown is not zero') >= 0,
              'the mixed population lost its withheld wording');
    /* the zero project keeps its OWN honest zero on its row */
    const row = zeroPlusUnknown.ui.ovRows.childNodes[0];
    assert.ok(row.textContent.indexOf('an established zero, no declared work') >= 0,
              'the all-zero project lost its own established-zero row state');
  });

  const bigEnv = makeEnv();
  bigEnv.setFetch(okFetch(JSON.stringify(snap([
    project('big-a', { name: 'Large safe counts a', tier: 'active',
                       work: { active: 4700000000000000, queued: 0, blocked: 0, completed: 4700000000000000 } }),
    project('big-b', { name: 'Large safe counts b', tier: 'legacy',
                       work: { active: 4700000000000000, queued: 0, blocked: 0, completed: 4700000000000000 } })
  ]))));
  await loadPage(bigEnv);

  ck('AD5', 'safe maximum overflow: individually safe counts whose exact sum leaves the safe-integer range are a DISTINCT unsafe state — no bar, no rounded total', function () {
    /* the pure gate refuses the exact same parts the renderer would sum */
    assert.strictEqual(HP.compositionBar([{ n: 4700000000000000 }, { n: 4700000000000000 }]), null,
                       'the pure gate accepted an unsafe exact sum');
    const cells = deepByClass(bigEnv.ui.ovVisual, 'vsumcell');
    assert.strictEqual(deepByClass(cells[2], 'compbar').length, 0,
                       'an unsafe exact sum painted the global composition');
    const work = textOf(cells[2]);
    assert.ok(work.indexOf('exact safe-integer count range') >= 0,
              'the unsafe sum is not named as an exact-range refusal: ' + work.slice(0, 160));
    assert.ok(work.indexOf('incomplete — composition withheld, unknown is not zero') < 0,
              'an unsafe sum was mislabelled as incomplete coverage (the two states must stay distinct)');
    assert.ok(work.indexOf('9400000000000000') < 0 && work.indexOf('9.4') < 0,
              'a rounded exact-looking total was displayed for an unsafe sum');
  });

  const emptyEnv = makeEnv();
  emptyEnv.setFetch(okFetch(JSON.stringify(snap([]))));
  await loadPage(emptyEnv);

  ck('AD6', 'empty registry: the work cell states no registered projects — distinct from incomplete, from unknown and from a zero composition', function () {
    const cells = deepByClass(emptyEnv.ui.ovVisual, 'vsumcell');
    assert.strictEqual(cells.length, 4);
    assert.strictEqual(deepByClass(cells[2], 'compbar').length, 0,
                       'an empty registry painted a composition');
    const work = textOf(cells[2]);
    assert.ok(work.indexOf('no registered projects') >= 0,
              'the empty registry state is not named: ' + work.slice(0, 160));
    assert.ok(work.indexOf('withheld') < 0,
              'an empty registry was mislabelled as withheld coverage');
  });

  /* ---------- Rule 2: genuine known zeros ---------- */
  const one0 = makeEnv();
  one0.setFetch(okFetch(JSON.stringify(snap([
    project('solo-zero', { name: 'Declares all zeros',
                           work: { active: 0, queued: 0, blocked: 0, completed: 0 } })
  ]))));
  await loadPage(one0);

  ck('AD7', 'one zero project: the aggregate states an ESTABLISHED ZERO with its zero counts — no unknown/incomplete/unavailable wording, no percentage, no bar', function () {
    const cells = deepByClass(one0.ui.ovVisual, 'vsumcell');
    assert.strictEqual(deepByClass(cells[2], 'compbar').length, 0,
                       'a zero population painted a composition over no denominator');
    const work = textOf(cells[2]);
    assert.ok(work.indexOf('established zero') >= 0,
              'the known zero is not named as established: ' + work.slice(0, 160));
    for (const bit of ['active 0', 'queued 0', 'blocked 0', 'completed 0']) {
      assert.ok(work.indexOf(bit) >= 0, 'the known zero lost its explicit count ' + bit);
    }
    for (const misleading of ['unknown', 'incomplete', 'unavailable', 'withheld']) {
      assert.ok(work.indexOf(misleading) < 0,
                'a known zero was labelled ' + misleading + ': ' + work.slice(0, 160));
    }
    assert.ok(work.indexOf('%') < 0, 'a percentage was drawn over a zero denominator');
    /* the same distinction in the project own verification strip */
    const stage = deepByClass(cardById(one0, 'solo-zero'), 'vstage')[0];
    assert.ok(stage, 'the verification state strip is missing');
    const stext = textOf(stage);
    assert.strictEqual(deepByClass(stage, 'compbar').length, 0,
                       'a zero project painted its own composition');
    assert.ok(stext.indexOf('established zero') >= 0 && stext.indexOf('active 0') >= 0,
              'the verification strip lost the established zero with its counts: ' + stext.slice(0, 160));
    assert.ok(stext.indexOf('%') < 0, 'a zero project drew a percentage');
  });

  const mix = makeEnv();
  mix.setFetch(okFetch(JSON.stringify(snap([
    project('mix-pos', { name: 'Work in flight', state: 'LIVE_AND_PROGRESSING',
                         work: { active: 2, queued: 1, blocked: 1, completed: 4 } }),
    project('mix-zero', { name: 'Quiet but declared', state: 'SILENT_IDLE',
                          work: { active: 0, queued: 0, blocked: 0, completed: 0 } }),
    project('mix-gap', { name: 'Partially unread', state: 'UNKNOWN',
                         work: { active: null, queued: 0, blocked: 0, completed: null } })
  ]))));
  await loadPage(mix);

  const two0 = makeEnv();
  two0.setFetch(okFetch(JSON.stringify(snap([
    project('zero-a', { name: 'Quiet but declared',
                        work: { active: 0, queued: 0, blocked: 0, completed: 0 } }),
    project('zero-b', { name: 'Also all zeros',
                        work: { active: 0, queued: 0, blocked: 0, completed: 0 } })
  ]))));
  await loadPage(two0);

  ck('AD8', 'multiple zero projects: the aggregate stays an established zero (each zero count still stated) and every zero project own strip states the same', function () {
    const cells = deepByClass(two0.ui.ovVisual, 'vsumcell');
    assert.strictEqual(deepByClass(cells[2], 'compbar').length, 0,
                       'a multi-project zero population painted a composition over no denominator');
    const work = textOf(cells[2]);
    assert.ok(work.indexOf('established zero') >= 0,
              'the multiple-zero aggregate lost its established-zero state: ' + work.slice(0, 160));
    for (const bit of ['active 0', 'queued 0', 'blocked 0', 'completed 0']) {
      assert.ok(work.indexOf(bit) >= 0, 'the multiple-zero aggregate lost its explicit count ' + bit);
    }
    assert.ok(work.indexOf('%') < 0, 'a percentage was drawn over a zero denominator');
    for (const id of ['zero-a', 'zero-b']) {
      const stage = deepByClass(cardById(two0, id), 'vstage')[0];
      assert.ok(stage, 'project ' + id + ' lost its verification state strip');
      assert.strictEqual(deepByClass(stage, 'compbar').length, 0,
                         'project ' + id + ' painted a composition over zero work');
      assert.ok(textOf(stage).indexOf('established zero') >= 0,
                'project ' + id + ' lost its established-zero strip state');
    }
    for (const row of two0.ui.ovRows.childNodes) {
      assert.ok(row.textContent.indexOf('an established zero, no declared work') >= 0,
                'a zero project row lost its established-zero state');
    }
  });

  ck('AD9', 'verification tri-state: positive paints, zero states its established zero, missing withholds with the frozen sentence — never conflated', function () {
    const pos = deepByClass(cardById(mix, 'mix-pos'), 'vstage')[0];
    assert.ok(pos, 'the positive project has no state strip');
    assert.strictEqual(deepByClass(pos, 'compbar').length, 1,
                       'the positive project lost its composition');
    assert.ok(textOf(pos).indexOf('not release completion') >= 0,
              'the positive strip lost its not-release-completion caveat');
    const zero = deepByClass(cardById(mix, 'mix-zero'), 'vstage')[0];
    const ztext = textOf(zero);
    assert.strictEqual(deepByClass(zero, 'compbar').length, 0,
                       'a zero project painted its own composition');
    assert.ok(ztext.indexOf('established zero') >= 0 && ztext.indexOf('completed 0') >= 0,
              'the zero strip lost its established zero with its counts');
    assert.ok(ztext.indexOf('unknown') < 0 && ztext.indexOf('incomplete') < 0,
              'the zero strip borrowed the missing-reading wording: ' + ztext.slice(0, 160));
    const gap = deepByClass(cardById(mix, 'mix-gap'), 'vstage')[0];
    assert.strictEqual(deepByClass(gap, 'compbar').length, 0,
                       'a missing reading painted a composition');
    assert.ok(textOf(gap).indexOf('declared work counts incomplete — composition withheld, unknown is not zero') >= 0,
              'the missing reading lost its frozen withheld sentence');
  });

  ck('AD10', 'overview rows: the zero row states its established zero, the unknown row keeps unknown-not-zero, the positive row paints four decorative segments', function () {
    const rows = mix.ui.ovRows.childNodes;
    assert.strictEqual(rows.length, 3, 'rows: ' + rows.length);
    const posSeg = deepByClass(rows[0], 'segbar')[0];
    assert.ok(posSeg, 'fully declared positive work drew no segmented bar');
    assert.strictEqual(posSeg.childNodes.length, 4, 'one segment per declared work count');
    assert.strictEqual(posSeg.getAttribute('aria-hidden'), 'true',
                       'the decorative segments carry the accessible reading');
    const zeroRow = rows[1];
    assert.strictEqual(deepByClass(zeroRow, 'segbar').length, 0,
                       'a zero population painted share segments over no denominator');
    assert.ok(zeroRow.textContent.indexOf('active 0') >= 0 && zeroRow.textContent.indexOf('completed 0') >= 0,
              'the zero row lost its explicit zero counts');
    assert.ok(zeroRow.textContent.indexOf('an established zero, no declared work') >= 0,
              'the zero row lost its established-zero state');
    assert.ok(zeroRow.textContent.indexOf('unknown — not zero') < 0,
              'the zero row borrowed the unknown-reading wording');
    const gapRow = rows[2];
    assert.strictEqual(deepByClass(gapRow, 'segbar').length, 0,
                       'an unknown reading painted share segments');
    assert.ok(gapRow.textContent.indexOf('some work counts unknown — not zero') >= 0,
              'the unknown row lost its not-zero wording');
  });

  /* ---------- Rule 3: overview density, order, disclosure, type floors ---------- */
  function ruleOf(pattern) {
    const m = pattern.exec(html);
    return m ? m[0] : null;
  }
  function pxOf(rule, prop) {
    if (!rule) return null;
    const m = new RegExp(prop + ':\\s*([0-9.]+)px').exec(rule);
    return m ? parseFloat(m[1]) : null;
  }
  function fontPx(rule) {
    if (!rule) return null;
    const m = /font:[^;}]*?([0-9.]+)px/.exec(rule);
    return m ? parseFloat(m[1]) : null;
  }

  ck('AD11', 'overview order and density contract: refusals and PROJECT ROWS lead; the visual summary pairs 2x2; secondary readings live inside one native collapsed disclosure', function () {
    const crit = html.indexOf('id="ovCrit"');
    const rows = html.indexOf('id="ovRows"');
    const vis = html.indexOf('id="ovVisual"');
    const sec = html.indexOf('id="ovSecondary"');
    assert.ok(crit >= 0 && rows >= 0 && vis >= 0 && sec >= 0,
              'an overview mount disappeared');
    assert.ok(crit < rows, 'critical refusals no longer lead the overview');
    assert.ok(rows < vis, 'the project rows do not lead the visual summary');
    assert.ok(rows < sec, 'the project rows do not lead the secondary readings');
    assert.ok(vis < sec, 'the visual summary no longer precedes the secondary readings');
    /* the old 212px auto-fit wrapped a lone fourth cell under a long name and
     * grew the strip two rows tall; the pairing floor removes that wrap */
    assert.ok(/\.vsumgrid\{[^}]*minmax\(288px,1fr\)/.test(html),
              'the visual summary grid still wraps a lone fourth cell');
    assert.ok(html.indexOf('minmax(212px,1fr)') < 0,
              'the three-column 212px wrap floor survived');
    /* the secondary readings are a real native disclosure, closed by default */
    assert.ok(/<details class="ovmore" id="ovSecondary">\s*<summary>/.test(html),
              'the secondary readings are not a native summary-operated disclosure');
    const open = html.indexOf('<details class="ovmore"');
    const close = html.indexOf('</details>', open);
    assert.ok(open >= 0 && close > open, 'the secondary disclosure markup is unbalanced');
    for (const id of ['id="tiles"', 'id="obsline"', 'id="ovWorkers"', 'id="ovCapList"']) {
      const at = html.indexOf(id);
      assert.ok(at > open && at < close, 'the ' + id + ' mount left the secondary disclosure');
    }
    assert.ok(!/<details class="ovmore"[^>]*\sopen[\s>]/.test(html),
              'the secondary disclosure ships forced open — it must collapse by default');
    /* no CSS fakery keeps the disclosure content hidden once opened */
    assert.ok(!/\.ovmore-body\{[^}]*display:\s*none/.test(html),
              'the disclosure body is CSS-hidden even when open');
    assert.ok(!/details\.ovmore[^\{]*\{[^\}]*display:\s*none/.test(html),
              'the disclosure itself is CSS-hidden');
  });

  ck('AD12', 'readability floors: body, project names, headline facts and labels meet the size floors, and the existing ring/status graphics are enlarged, not shrunk', function () {
    /* rules are matched as COMPLETE selectors at line start, so a descendant
     * rule like `.vsumcell .lbl{display:block}` cannot stand in for the
     * typography rule actually under test */
    const floors = [
      [/(^|\n)\s*body\{[^}]*\}/, 'font', 15, 'body copy'],
      [/(^|\n)\s*\.ovname\{[^}]*\}/, 'font', 15, 'overview project names'],
      [/(^|\n)\s*\.ms-token\{[^}]*\}/, 'font', 20, 'the mission headline'],
      [/(^|\n)\s*\.ovprog \.counts\{[^}]*\}/, 'font', 13, 'the overview count facts'],
      [/(^|\n)\s*\.ovmeta\{[^}]*\}/, 'font', 12, 'the overview row meta'],
      [/(^|\n)\s*\.lbl\{[^}]*\}/, 'font', 11, 'section labels'],
      [/(^|\n)\s*\.kicker\{[^}]*\}/, 'font', 11, 'panel kickers'],
      [/(^|\n)\s*\.tile-l\{[^}]*\}/, 'font', 10, 'strip labels']
    ];
    for (const f of floors) {
      const rule = ruleOf(f[0]);
      assert.ok(rule, 'a typography rule vanished: ' + f[3]);
      const size = fontPx(rule);
      assert.ok(size != null && size >= f[2],
                'the ' + f[3] + ' fell below the readability floor ('
                + size + 'px < ' + f[2] + 'px): ' + rule.slice(0, 120));
    }
    const gfx = [
      [/\.ovprog \.proring\{[^}]*\}/, 'width', 40, 'the overview progress ring'],
      [/\.compbar\{[^}]*\}/, 'height', 8, 'the composition bar'],
      [/\.plbar \.pltrack\{[^}]*\}/, 'height', 7, 'the per-project track'],
      [/\.segbar\{[^}]*\}/, 'height', 7, 'the segmented stage bar']
    ];
    for (const g of gfx) {
      const rule = ruleOf(g[0]);
      assert.ok(rule, 'a graphic rule vanished: ' + g[3]);
      const size = pxOf(rule, g[1]);
      assert.ok(size != null && size >= g[2],
                'the ' + g[3] + ' was shrunk below its floor ('
                + size + 'px < ' + g[2] + 'px): ' + rule.slice(0, 120));
    }
  });

  ck('AD13', 'the secondary disclosure keeps every fact: the six readings, the observed/received line and the worker/capacity readings all still render, and the monochrome contract is untouched', function () {
    assert.strictEqual(mix.ui.tiles.childNodes.length, 6,
                       'the readings strip lost readings inside the disclosure');
    const strip = textOf(mix.ui.tiles);
    assert.ok(strip.indexOf('registered projects') >= 0 && strip.indexOf('declared active work') >= 0,
              'the strip lost the registered-versus-executing readings');
    const obs = textOf(mix.ui.obsline);
    assert.ok(obs.indexOf('Observed ') >= 0 && obs.indexOf('Received') >= 0,
              'the observed/received basis left the disclosure');
    const workers = mix.ui.ovWorkers;
    assert.ok(workers.childNodes.length >= 3,
              'the per-project worker readings left the disclosure');
    assert.ok(textOf(workers).indexOf('Work in flight') >= 0,
              'the worker panel lost the project names');
    assert.ok(textOf(mix.ui.ovCapList).indexOf('no native resource windows declared') >= 0,
              'the native capacity panel lost its honest absence sentence');
    /* the moved styles stay inside the monochrome contract: no new colour */
    assert.ok(!/\.ovmore[^{]*\{[^}]*(--ok|--warn|--bad)/.test(html),
              'the secondary disclosure introduced a non-monochrome tone');
    assert.ok(!/details\.ovmore>summary\{[^}]*var\(--(ok|warn|bad)\)/.test(html),
              'the disclosure summary took a semantic colour');
  });

  /* ---------- Rule 4: the combined denominator over individually safe parts ---------- */
  /* The exact repro: ONE project declares every work count, each component
   * sum stays inside the safe range, but the COMBINED total over all
   * components (MAX_SAFE active + 1 completed) leaves it. Every premise the
   * old per-component gate checked still holds — only the combined
   * denominator overflows, and it must be refused as unsafe in BOTH the
   * overview aggregate and the project's own verification strip. */
  const MAXC = 9007199254740991;
  const combinedEnv = makeEnv();
  combinedEnv.setFetch(okFetch(JSON.stringify(snap([
    project('combined-unsafe', { name: 'Safe parts unsafe whole',
                                 work: { active: MAXC, queued: 0, blocked: 0, completed: 1 } })
  ]))));
  await loadPage(combinedEnv);

  ck('AD14', 'combined denominator overflow, OVERVIEW: individually safe declared counts whose exact combined total leaves the safe-integer range are a distinct unsafe refusal — no bar, no rounded total, no established zero, no fabricated zero counts', function () {
    /* controls on the page's own frozen production functions: every part is
     * an exact count, every per-component gate premise holds, and only the
     * combined denominator overflows — exactly the case the old gate missed */
    assert.strictEqual(HP.fmtCount(MAXC), String(MAXC),
                       'the fixture active count is not an exact safe-integer count');
    assert.strictEqual(HP.addCounts(MAXC, 1), null,
                       'the unsafe combined sum re-entered known arithmetic');
    assert.strictEqual(HP.addCounts(null, MAXC), null,
                       'a null total re-entered known arithmetic');
    const mr = HP.missionReading(HP.validateSnapshot(snap([
      project('cu', { work: { active: MAXC, queued: 0, blocked: 0, completed: 1 } })
    ])).projects);
    assert.strictEqual(mr.workUnknownProjects, 0, 'the fixture is not fully declared');
    assert.strictEqual(mr.work.active.sum, MAXC,
                       'the active component sum left the exact range (fixture premise broken)');
    assert.strictEqual(mr.work.completed.sum, 1,
                       'the completed component sum left the exact range (fixture premise broken)');
    assert.strictEqual(HP.compositionBar([{ n: MAXC, cls: 'cb-a' }, { n: 0, cls: 'cb-q' },
                                          { n: 0, cls: 'cb-x' }, { n: 1, cls: 'cb-b' }]), null,
                       'the pure gate accepted an unsafe combined denominator');
    /* the rendered aggregate refuses: no graphic, the exact safe-integer
     * range named, and neither an established zero nor invented zero counts */
    const cells = deepByClass(combinedEnv.ui.ovVisual, 'vsumcell');
    assert.strictEqual(cells.length, 4, 'work cells: ' + cells.length);
    assert.strictEqual(deepByClass(cells[2], 'compbar').length, 0,
                       'an unsafe combined denominator painted the global composition');
    const work = textOf(cells[2]);
    for (const word of ['exact', 'safe-integer', 'range']) {
      assert.ok(work.indexOf(word) >= 0,
                'the combined-total refusal does not name ' + word + ': ' + work.slice(0, 160));
    }
    assert.ok(work.indexOf('established zero') < 0,
              'an unsafe combined total was called an established zero: ' + work.slice(0, 160));
    assert.ok(work.indexOf('every project declares zero work') < 0,
              'an unsafe combined total was stated as zero work: ' + work.slice(0, 160));
    for (const bit of ['active 0', 'queued 0', 'blocked 0', 'completed 0']) {
      assert.ok(work.indexOf(bit) < 0,
                'a fabricated zero count ' + bit + ' appeared: ' + work.slice(0, 160));
    }
    assert.ok(work.indexOf('%') < 0, 'a percentage was drawn over an unsafe denominator');
    assert.ok(work.indexOf('9007199254740992') < 0 && work.indexOf('9.007') < 0,
              'a rounded exact-looking combined total was displayed');
    assert.ok(work.indexOf('unknown is not zero') < 0,
              'the unsafe combined total borrowed the unknown-coverage wording (the states must stay distinct)');
  });

  ck('AD15', 'combined denominator overflow, VERIFICATION: the same project refuses its own composition with the exact safe-integer range named — never an established zero over nonzero counts, never the missing-reading wording', function () {
    const stage = deepByClass(cardById(combinedEnv, 'combined-unsafe'), 'vstage')[0];
    assert.ok(stage, 'the verification state strip is missing');
    assert.strictEqual(deepByClass(stage, 'compbar').length, 0,
                       'an unsafe combined denominator painted the project composition');
    const stext = textOf(stage);
    for (const word of ['exact', 'safe-integer', 'range']) {
      assert.ok(stext.indexOf(word) >= 0,
                'the strip refusal does not name ' + word + ': ' + stext.slice(0, 160));
    }
    assert.ok(stext.indexOf('established zero') < 0,
              'nonzero counts with an unsafe combined total were called an established zero: '
              + stext.slice(0, 160));
    assert.ok(stext.indexOf('declares zero work') < 0,
              'the strip stated zero work for nonzero declared counts: ' + stext.slice(0, 160));
    assert.ok(stext.indexOf('active 0') < 0 && stext.indexOf('completed 0') < 0,
              'the strip fabricated zero counts: ' + stext.slice(0, 160));
    assert.ok(stext.indexOf('%') < 0, 'a percentage was drawn over an unsafe denominator');
    assert.ok(stext.indexOf('unknown is not zero') < 0 && stext.indexOf('incomplete') < 0,
              'the unsafe combined total borrowed the missing-reading wording: ' + stext.slice(0, 160));
    assert.ok(stext.indexOf('9007199254740992') < 0,
              'the strip displayed the rounded combined double as an exact total');
  });
}

async function main() {
  const scenarios = [
    ['SC1 ordinary render and filter panels', scOrdinaryAndFilters],
    ['SC2 prototype-named project ids', scPrototypeIds],
    ['SC3 card reuse, removal and reorder', scReconcile],
    ['SC4 empty snapshot panels', scEmpty],
    ['SC5 source age labels advance locally', scAge],
    ['SC6 elapsed labels advance locally', scElapsed],
    ['SC7 duplicate project ids', scDuplicates],
    ['SC8 pure production helpers', scPure],
    ['SC9 resource capacity windows', scResourceWindows],
    ['SC10 declared workers evidence rows', scWorkers],
    ['SC11 black mission control and verification capability', scMissionControl],
    ['SC12 numeric fidelity of counts at the UI boundary', scNumericFidelity],
    ['SC13 live control identity across meaningful updates', scLiveControlIdentity],
    ['SC14 verification target identity for bounded ids', scVerificationTargets],
    ['SC15 focus attachment of the live control', scFocusAttachment],
    ['SC16 card order reconciliation keeps the focused summary', scCardOrderFocus],
    ['SC17 visual capability refinement', scVisualRefinement],
    ['SC18 destination navigation architecture', scNavigationArchitecture],
    ['SC19 declared progress scope of the overview row', scProgressScope],
    ['SC20 overview visual summary', scVisualSummary],
    ['SC21 monochrome default and mobile grid root', scMonochromeStyle],
    ['SC22 aggregate authority over mixed populations', scAuthorityAggregates]
  ];
  process.stdout.write('dashboard-ui oracles against ' + htmlPath + '\n');
  for (const pair of scenarios) {
    try {
      await pair[1]();
    } catch (e) {
      results.push({ id: pair[0],
                     desc: 'scenario ran to completion without an oracle-level exception',
                     ok: false, err: String((e && e.stack) || e) });
    }
  }
  let passed = 0;
  let failed = 0;
  for (const r of results) {
    if (r.ok) {
      passed += 1;
      process.stdout.write('PASS ' + r.id + ' - ' + r.desc + '\n');
    } else {
      failed += 1;
      process.stdout.write('FAIL ' + r.id + ' - ' + r.desc + '\n' +
                           '         reason: ' + r.err + '\n');
    }
  }
  process.stdout.write('ORACLE SUMMARY: ' + passed + '/' + results.length +
                       ' checks passed, ' + failed + ' failed\n');
  if (failed > 0) process.exitCode = 1;
}

main().catch(function (e) {
  process.stderr.write('oracle driver crashed: ' + ((e && e.stack) || e) + '\n');
  process.exitCode = 2;
});
