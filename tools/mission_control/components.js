'use strict';
/* Mission Control — shared rendering primitives.
 *
 * Every untrusted value reaches markup only through MCDomain.esc / clampText first; the
 * builders below never interpolate raw input into HTML. Charts are neutral geometry (SVG
 * strokes, divs) with aria labels carrying the exact counts; an unmeasured reading draws the
 * hatched unknown state and never a fabricated 0%. The approved visual
 * grammar (ring / bar / segments / chips / facts / heatmap / glass dialog) is preserved.
 */
(function (global) {
  const D = global.MCDomain;
  const esc = D.esc;
  const fmt = (n) => D.fmtInt(n);

  const ICONS = {
    overview: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
    projects: 'M3 7h6l2 2h10v11H3zM3 7V4h7l2 3h8v2',
    execution: 'M4 4h5v5H4zM15 15h5v5h-5zM6.5 9v9H15M9 6.5h9V15',
    quality: 'M5 3h14v18H5zM8 12l3 3 6-7',
    activity: 'M4 4v16h16M7 13l4-4 4 3 5-8',
    capacity: 'M3 18a9 9 0 0118 0M12 18l5-8',
    decisions: 'M4 4h16v12H9l-5 4zM8 8h8M8 12h5',
    settings: 'M4 6h16M4 12h16M4 18h16M9 3v6M15 9v6M10 15v6',
    git: 'M6 3v12a4 4 0 004 4h8M6 7h9a3 3 0 013 3v9M3 3h6M15 19h6',
    sidebar: 'M3 4h18v16H3zM9 4v16M5.5 8h1M5.5 12h1M5.5 16h1',
  };
  const icon = (id) => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.3" aria-hidden="true"><path d="' + (ICONS[id] || ICONS.projects) + '"/></svg>';
  const glyph = (s, solid) => '<span class="glyph ' + (solid ? 'solid' : '') + '" aria-hidden="true">' + esc(s) + '</span>';
  const chip = (s, active) => '<span class="chip ' + (active ? 'active' : '') + '">' + esc(s) + '</span>';
  const modeTag = (mode) => mode === 'demo' ? '<span class="mode-tag">DEMO / SYNTHETIC DATA</span>' : '<span class="mode-tag">REAL / OBSERVED</span>';
  const head = (t, detail) => '<div class="panel-header"><h2>' + esc(t) + '</h2>' + (detail || '') + '</div>';
  const arrow = '<span class="arrow" aria-hidden="true">↗</span>';
  const fact = (a, b, sub) => '<div class="fact"><span>' + esc(a) + '</span><b>' + esc(b) + (sub ? '<small>' + esc(sub) + '</small>' : '') + '</b></div>';
  const stat = (label, value, note) => '<div><div class="label">' + esc(label) + '</div><div class="value">' + esc(value) + '</div>' + (note ? '<small>' + esc(note) + '</small>' : '') + '</div>';
  const properties = (rows) => '<div class="property-grid">' + rows.map(([a, b]) => '<div><span>' + esc(a) + '</span><b>' + esc(b) + '</b></div>').join('') + '</div>';
  const route = (page, cls, html, opts) => {
    const o = opts || {};
    return '<a class="' + cls + '" href="#' + esc(page) + (o.project ? '/' + esc(o.project) : '') + '" data-page="' + esc(page) + '"'
      + (o.project ? ' data-project="' + esc(o.project) + '"' : '')
      + (o.cap ? ' data-cap="' + esc(o.cap) + '"' : '') + (o.task ? ' data-task="' + esc(o.task) + '"' : '')
      + (o.label ? ' aria-label="' + esc(o.label) + '"' : '') + '>' + html + '</a>';
  };
  const button = (text, action, attrs, cls) => '<button class="' + (cls || '') + '" data-action="' + esc(action) + '" ' + (attrs || '') + '>' + esc(text) + '</button>';
  const freshnessChip = (verdict) => '<span class="freshness-chip" data-verdict="' + esc(verdict || 'UNKNOWN') + '">' + esc(verdict || 'UNKNOWN') + '</span>';

  /* Measured ring: drawn only when both counts are established; otherwise the unknown ring. */
  function ring(n, d, cls, label) {
    const p = D.percentOf(n, d);
    const known = p !== null;
    const ringLabel = label != null ? String(label) : known ? p + '%' : '—';
    const ariaLabel = known ? esc(n) + ' of ' + esc(d) + '; ' + p + ' percent'
      : (label != null && ringLabel !== '—' ? esc(ringLabel) + '; Unmeasured, not zero' : 'Unmeasured, not zero');
    return '<div class="ring ' + (cls || '') + ' ' + (known ? '' : 'unknown') + '" role="img" aria-label="'
      + ariaLabel + '"><svg viewBox="0 0 100 100" aria-hidden="true"><circle cx="50" cy="50" r="44" fill="none" stroke="#3a3a3a" stroke-width="6"'
      + (known ? '' : ' stroke-dasharray="3 5"') + '/>'
      + (known ? '<circle cx="50" cy="50" r="44" fill="none" stroke="#eee" stroke-width="6" pathLength="100" stroke-dasharray="' + p + ' 100"/>' : '')
      + '</svg><strong>' + esc(ringLabel) + '</strong></div>';
  }
  // Canvas metrics can differ from rendered ink by about 1px across engines.
  const KEEP_CLEARANCE_PX = 0.1;
  // Reduced labels retain at least 1px plus 0.5px for sub-pixel rounding.
  const REDUCE_CLEARANCE_PX = 1.5;
  function ringLabelPlan({ sizePx, preferredPx, scale, measure }) {
    if (!Number.isFinite(sizePx) || sizePx <= 0 || !Number.isFinite(preferredPx) || preferredPx <= 0) return null;
    const pref = Math.max(11, preferredPx);
    const radius = 0.41 * sizePx;
    const fits = (f, clearance) => {
      const m = measure(f);
      return Math.hypot(Math.abs(m.dx) + m.width / 2, Math.abs(m.dy) + m.height / 2) <= radius - clearance;
    };
    if (fits(pref, KEEP_CLEARANCE_PX)) return { placement: 'inside', fontPx: pref };
    for (let f = Math.floor(pref * 4) / 4; f >= 11; f -= 0.25) {
      if (f < pref && fits(f, REDUCE_CLEARANCE_PX)) return { placement: 'inside', fontPx: f };
    }
    const factor = Number.isFinite(scale) ? scale : 1;
    return { placement: 'outside', fontPx: Math.max(11, Math.min(pref, 12 * factor)) };
  }
  function fitRingLabels(root) {
    if (typeof document === 'undefined' || !root) return;
    const rings = [];
    if (root.matches && root.matches('.ring')) rings.push(root);
    if (root.querySelectorAll) rings.push(...root.querySelectorAll('.ring'));
    const items = rings.map((ring) => ({ ring, strong: ring.querySelector('strong') })).filter((x) => x.strong);
    for (const { ring, strong } of items) {
      ring.classList.remove('ring-label-outside');
      ring.style.removeProperty('margin-bottom');
      ring.style.removeProperty('margin-left');
      ring.style.removeProperty('margin-right');
      strong.style.removeProperty('font-size');
    }
    let ctx = null;
    const canvas = document.createElement('canvas');
    ctx = canvas.getContext('2d');
    const plans = items.map(({ ring, strong }) => {
      const ringStyle = getComputedStyle(ring);
      const labelStyle = getComputedStyle(strong);
      const sizePx = parseFloat(ringStyle.width);
      const preferredPx = parseFloat(labelStyle.fontSize);
      const scale = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--scale'));
      const marginBottom = parseFloat(ringStyle.marginBottom) || 0;
      const text = strong.textContent;
      const n = [...text].length;
      const ls = parseFloat(labelStyle.letterSpacing) || 0;
      const measure = (f) => {
        ctx.font = labelStyle.fontStyle + ' ' + labelStyle.fontWeight + ' ' + f + 'px ' + labelStyle.fontFamily;
        const m = ctx.measureText(text);
        const width = m.actualBoundingBoxLeft + m.actualBoundingBoxRight + ls * (n - 1);
        const height = m.actualBoundingBoxAscent + m.actualBoundingBoxDescent;
        const advance = m.width + ls * n;
        let dy;
        if (Number.isFinite(m.fontBoundingBoxAscent) && Number.isFinite(m.fontBoundingBoxDescent)) {
          dy = ((m.actualBoundingBoxDescent - m.actualBoundingBoxAscent)
            - (m.fontBoundingBoxDescent - m.fontBoundingBoxAscent)) / 2;
        } else dy = Math.abs(m.actualBoundingBoxAscent - m.actualBoundingBoxDescent) / 2;
        const dx = (m.actualBoundingBoxRight - m.actualBoundingBoxLeft + ls * (n - 1)) / 2 - advance / 2;
        return { width, height, dx, dy, advance };
      };
      const plan = ringLabelPlan({ sizePx, preferredPx, scale, measure });
      const plannedAdvance = plan ? measure(plan.fontPx).advance : 0;
      return { ring, strong, sizePx, preferredPx, marginBottom, plannedAdvance, plan };
    });
    for (const item of plans) {
      const { ring, strong, preferredPx, marginBottom, plannedAdvance, plan } = item;
      if (!plan) continue;
      if (plan.placement === 'inside') {
        if (plan.fontPx !== preferredPx) strong.style.fontSize = (Math.round(plan.fontPx * 100) / 100) + 'px';
      } else {
        strong.style.fontSize = (Math.round(plan.fontPx * 100) / 100) + 'px';
        ring.classList.add('ring-label-outside');
        ring.style.marginBottom = Math.max(marginBottom, Math.ceil(4 + 1.2 * plan.fontPx)) + 'px';
        if (plannedAdvance > item.sizePx) {
          const side = Math.ceil((plannedAdvance - item.sizePx) / 2) + 'px';
          ring.style.marginLeft = side;
          ring.style.marginRight = side;
        }
      }
    }
  }
  function bar(n, d) {
    const p = D.percentOf(n, d);
    return p === null
      ? '<div class="unknown-track" role="img" aria-label="Reading unavailable, not zero"></div>'
      : '<div class="track" role="img" aria-label="' + esc(n) + ' of ' + esc(d) + '"><i style="width:' + (n / d * 100) + '%"></i></div>';
  }
  function segments(counts) {
    const values = Object.entries(counts).filter(([, v]) => typeof v === 'number');
    const total = values.reduce((s, [, v]) => D.addExact(s, v) ?? 0, 0);
    if (!total) return '<div class="unknown-track" role="img" aria-label="No established distribution"></div>';
    return '<div class="segmented" role="img" aria-label="' + values.map(([k, v]) => esc(k) + ' ' + esc(v)).join(', ') + '">'
      + values.filter(([, n]) => n > 0).map(([k, n]) => '<i class="' + esc(k) + '" style="width:' + (n / total * 100) + '%"></i>').join('') + '</div>';
  }
  function histogram(values, labels) {
    const nums = values.map((v) => (D.isCount(v) ? v : 0));
    const max = Math.max(1, ...nums);
    return '<div class="histogram" role="img" aria-label="Series: ' + nums.map((n, i) => esc(labels ? labels[i] : i) + ' ' + n).join(', ') + '">'
      + nums.map((n, i) => '<div><i style="height:' + (n / max * 100) + '%"></i><span>' + n + '</span></div>').join('')
      + '</div><div class="chart-ticks"><span>' + esc(labels ? labels[0] : '') + '</span><span>' + esc(labels ? labels[Math.floor(labels.length / 2)] : '') + '</span><span>' + esc(labels ? labels[labels.length - 1] : '') + '</span></div>';
  }
  function etaBand(low, high, scaleMax) {
    const max = scaleMax || 90;
    if (!D.isFiniteNum(low) || !D.isFiniteNum(high) || low > high || low < 0) return '<div class="eta-band"></div>';
    return '<div class="eta-band" role="img" aria-label="Conditional range ' + low + ' to ' + high + ' minutes on a 0 to ' + max + ' minute scale"><i style="left:' + (low / max * 100) + '%;width:' + ((high - low) / max * 100) + '%"></i></div>';
  }
  const etaText = (r) => r ? r : 'Unavailable';
  const unavailable = (title, detail, mode) => '<section class="panel fill"><div class="empty-state">' + ring(null, null)
    + '<div><h3>' + esc(title) + '</h3><p>' + esc(detail) + '</p></div></div>'
    + '<div class="scope-note">' + (mode === 'demo'
      ? 'This reading is not present in the synthetic fixture.'
      : 'REAL / OBSERVED mode substitutes nothing here. Unsupported readings stay explicitly unavailable; no synthetic value, zero count or inferred percentage fills the gap.') + '</div></section>';
  const observedNotice = (html) => '<section class="observed-notice">' + html + '</section>';

  /* Transport pill — connection state only, never a freshness verdict. */
  function connPill(state, label, detail) {
    return '<span class="conn-pill" data-state="' + esc(state) + '" id="conn-pill" role="status" title="' + esc(detail || '') + '"><span class="dot" aria-hidden="true"></span>' + esc(label) + '</span>';
  }

  /* Data health: ALL diagnostics live in ONE compact native disclosure (stable id
     "data-health") so a refused snapshot can never bury the projects under a default
     banner stack. The CLOSED summary keeps the critical refusal count and its meaning
     explicit; expanding shows both groups complete, escaped and clearly separated.
     Classification, counts and severity come unchanged from D.dataHealth — nothing is
     downgraded, merged or dropped. Native details/summary semantics carry the expanded
     state themselves, so no static (permanently false) aria-expanded is emitted.
     The SAME component renders the health dialog too, where the modal copy must not
     reuse the page's id: a second render context passes its own explicit id (a fixed
     local caller value, never authority data), escaped like any attribute value; the
     page call keeps the default "data-health" unchanged. Both the empty and populated
     forms honor it, so exactly one element owns each id per document. */
  function healthSection(health, id) {
    const healthId = typeof id === 'string' && id ? id : 'data-health';
    const crit = health ? health.critical : [];
    const grp = health ? health.grouped : [];
    if (!crit.length && !grp.length) {
      return '<details class="health-details" id="' + esc(healthId) + '"><summary>Data Health — no source warnings in this snapshot</summary></details>';
    }
    const summary = 'Data Health — '
      + (crit.length ? crit.length + ' critical authority/refusal diagnostic' + (crit.length === 1 ? '' : 's') : 'no critical refusals')
      + (grp.length ? ' · ' + grp.length + ' grouped warning' + (grp.length === 1 ? '' : 's') : '')
      + ' · expand for all details';
    const criticalList = crit.length
      ? '<div class="health-group">Critical — source refusals & unreadable readings (' + crit.length + ')</div>'
        + crit.map((c) => '<div class="critical-banner">' + glyph('!') + '<div><b>' + esc(c.source) + '</b><div class="route-note">' + esc(c.text) + '</div></div></div>').join('')
      : '';
    const groupedList = grp.length
      ? '<div class="health-group">Grouped source warnings (' + grp.length + ')</div>'
        + grp.map((g) => '<div class="health-item"><b>' + esc(g.source) + '</b><div>' + esc(g.text) + '</div></div>').join('')
      : '';
    return '<details class="health-details' + (crit.length ? ' has-critical' : '') + '" id="' + esc(healthId) + '"><summary>'
      + summary + '</summary><div class="health-list">' + criticalList + groupedList + '</div></details>';
  }

  /* Month labels for a UTC day range, derived from the OBSERVED range itself — never a
     hardcoded demo calendar. One label per month boundary the range crosses. */
  function monthLabels(startISO, endISO) {
    const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    const start = new Date(startISO + 'T00:00:00Z');
    const end = new Date(endISO + 'T00:00:00Z');
    if (isNaN(start.getTime()) || isNaN(end.getTime()) || end < start) return [];
    const out = [];
    let cursor = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth(), 1));
    while (cursor <= end) {
      out.push(MONTHS[cursor.getUTCMonth()]);
      cursor = new Date(Date.UTC(cursor.getUTCFullYear(), cursor.getUTCMonth() + 1, 1));
    }
    return out.length ? out : [MONTHS[start.getUTCMonth()]];
  }

  /* Heatmap: one cell per UTC day, buttons with roving tabindex, exact counts in the label.
     The range must come from an authoritative observation (pages derive it from the git
     contract's own observed_at / daily keys); days the contract covers but that carry no row
     are known zeros inside that observed window, while a missing window renders unavailable. */
  function heatmap(side, daily, startISO, endISO, opts) {
    const o = opts || {};
    const start = new Date(startISO + 'T00:00:00Z');
    if (isNaN(start.getTime())) return '<section class="panel heatmap-panel"><div class="empty-state"><p>No valid date range.</p></div></section>';
    const offset = start.getUTCDay();
    const cells = [];
    let total = 0;
    for (let i = 0; i < 371; i++) {
      const day = new Date(+start + (i - offset) * 86400000).toISOString().slice(0, 10);
      const inRange = day >= startISO && day <= endISO;
      const n = inRange && daily && D.isCount(daily[day]) ? daily[day] : 0;
      if (inRange) total = D.addExact(total, n) ?? total;
      cells.push(inRange
        ? '<button type="button" class="heat level-' + Math.min(n, 4) + '" tabindex="' + (i === offset ? 0 : -1)
          + '" data-heatmap-day="' + day + '" data-count="' + n + '" aria-label="' + day + ': ' + n + ' ' + esc(o.unit || 'commits') + ' (' + esc(side) + ')" title="' + day + ': ' + n + '"></button>'
        : '<span class="heat outside" aria-hidden="true"></span>');
    }
    const months = monthLabels(startISO, endISO);
    return '<section class="panel heatmap-panel">' + head(o.title || side,
      '<span class="heat-total">' + total + ' <small>' + esc(o.unit || 'commits') + ' / 365d</small></span>')
      + '<div class="heatmap-scroll"><div class="heatmap-months">' + months.map((m) => '<span>' + m + '</span>').join('') + '</div>'
      + '<div class="heatmap-with-axis"><div class="weekday-axis"><span>Sun</span><span>Mon</span><span>Tue</span><span>Wed</span><span>Thu</span><span>Fri</span><span>Sat</span></div>'
      + '<div class="heatmap-grid" role="group" aria-label="' + esc(side) + ' daily heatmap. Use arrow keys to navigate days.">' + cells.join('') + '</div></div></div>'
      + '<div class="heatmap-footer"><span class="day-reading" id="day-reading-' + esc(side) + '" aria-live="polite">Focus a day for exact count · arrow keys navigate</span>'
      + '<span class="heat-legend">Less ' + [0, 1, 2, 3, 4].map((n) => '<i class="heat level-' + n + '"></i>').join('') + ' More</span></div></section>';
  }
  /* Last-35-day strip. `endISO` is the AUTHORITATIVE observation date of the reading (the
     git contract's own observed_at, or its newest observed day) — never a hardcoded demo
     calendar. Without daily rows or an authoritative end there is no strip: an unobserved
     series is not a zero series. */
  function gitStrip(side, daily, endISO) {
    if (!daily) return '<div class="git-strip unknown-strip" role="img" aria-label="' + esc(side) + ' daily counts unobserved, not zero"></div>';
    let end = endISO && /^\d{4}-\d{2}-\d{2}$/.test(endISO) ? new Date(endISO + 'T00:00:00Z') : null;
    if (!end || isNaN(end.getTime())) {
      const keys = Object.keys(daily).sort();
      if (!keys.length) return '<div class="git-strip unknown-strip" role="img" aria-label="' + esc(side) + ' daily counts unobserved, not zero"></div>';
      end = new Date(keys[keys.length - 1] + 'T00:00:00Z');
    }
    const days = [];
    for (let i = 34; i >= 0; i--) days.push(new Date(+end - i * 86400000).toISOString().slice(0, 10));
    return '<div class="git-strip" role="img" aria-label="' + esc(side) + ' daily counts, ' + days[0] + ' to ' + days[34] + ', observed window">' + days.map((day) => {
      const n = D.isCount(daily[day]) ? daily[day] : 0;
      return '<i class="heat level-' + Math.min(n, 4) + '" title="' + day + ': ' + n + '"></i>';
    }).join('') + '</div>';
  }

  /* --- Settings page: complete appearance surface ---------------------------------------
   * Frozen cross-worker API: pages.settings delegates the WHOLE page to
   * MCComponents.appearanceSettings(ctx). The existing hooks stay byte-compatible —
   * every control is still a <select data-action="pref" data-pref="…"> over the frozen
   * D.PREF_KEYS allowlists plus the one reset-prefs button — and the page adds the live
   * preview and the computed-token readout. The preview is ISOLATED from the runtime:
   * every value in it is a literal of this file, marked UI EXAMPLE / STATIC PRESENTATION
   * DATA, and none of its quantities comes from (or can be confused with) a snapshot,
   * domain count or domain percentage. It re-renders from prefs on every apply, which is
   * how each advertised option shows at least one visible effect:
   *   tone → canvas/surface/preset cards · type → heading/body/secondary/meta sizes ·
   *   density → preview card inset + row rhythm · spacing → preview grid gaps ·
   *   graphs → chart heights + the single secondary-chart detail marker ·
   *   motion → hover/focus sample (static under reduce; under system the OS decides) ·
   *   tz → the same fixed sample moment in the selected zone · rail → the rail sample.
   * Option labels are human-readable and state the real effect; the stored value stays
   * the strict allowlisted token. Motion offers exactly two meaningful choices — system
   * follows the OS reduced-motion setting, reduce always disables — so there is no
   * redundant third 'off' preset and the OS accessibility rule is never weakened. */
  const SAMPLE_MOMENT_ISO = '2026-10-22T10:00:00+00:00'; /* fixed literal: never a clock read */
  /* Human-readable option labels (communicate the real effect of each choice); the
     submitted/stored value is always the strict allowlisted token beside them. */
  const OPTION_LABELS = {
    tone: { black: 'Pure black', graphite: 'Graphite', soft: 'Soft black' },
    type: { small: 'Small', standard: 'Standard', large: 'Large' },
    density: { compact: 'Compact', comfortable: 'Comfortable', spacious: 'Spacious' },
    spacing: { tight: 'Tight', standard: 'Standard', relaxed: 'Relaxed' },
    graphs: { compact: 'Compact', balanced: 'Balanced', full: 'Full' },
    motion: { system: 'System — follow the OS', reduce: 'On — always reduce' },
    tz: { System: 'System (display)', 'Europe/Rome': 'Europe/Rome (display)', UTC: 'UTC (display)' },
    rail: { expanded: 'Expanded', collapsed: 'Collapsed' },
  };
  function appearanceSettings(ctx) {
    const prefs = D.validatePrefs(ctx && ctx.prefs ? ctx.prefs : null); /* re-validated, never trusted as-is */
    const K = D.PREF_KEYS;
    const demo = ctx && ctx.mode === 'demo';
    const rows = [
      ['tone', 'Monochrome tone', 'pure black · graphite · soft black — neutral greys only, no accent color'],
      ['type', 'Type scale', 'small · standard · large — real re-sized text, never zoom'],
      ['density', 'Interface density', 'compact · comfortable · spacious — panel inset and row rhythm'],
      ['spacing', 'Panel spacing', 'tight · standard · relaxed — grid rhythm across all layouts'],
      ['graphs', 'Graph density', 'compact · balanced · full — detail markers only; core charts always stay'],
      ['motion', 'Reduced motion', 'system follows the OS setting · on always disables motion — the OS accessibility preference is never weakened'],
      ['tz', 'Display timezone', 'System · Europe/Rome · UTC — presentation only; source moments unchanged'],
      ['rail', 'Navigation rail', 'expanded or collapsed icon rail'],
    ];
    const select = (id, label, note) => '<label class="setting-row"><span><b>' + esc(label) + '</b><small>' + esc(note) + '</small></span>'
      + '<select data-action="pref" data-pref="' + esc(id) + '" aria-label="' + esc(label) + '">'
      + K[id].map((v) => '<option value="' + esc(v) + '"' + (prefs[id] === v ? ' selected' : '') + '>'
        + esc((OPTION_LABELS[id] && OPTION_LABELS[id][v]) || v) + '</option>').join('')
      + '</select></label>';
    const current = (name) => prefs.tone === name ? ' current' : '';
    const railItems = ['overview', 'projects', 'settings']
      .map((id) => '<span class="preview-rail-item">' + icon(id) + '<span class="preview-rail-label">' + esc(id) + '</span></span>').join('');
    /* ONE miniature list literal, reused verbatim by the preview and by every preset-
       comparison cell below — the comparison can only ever show the SAME sample list. */
    const sampleList = '<div class="preview-list">'
      + '<span class="preview-list-row"><b>row one</b><small>density follows the interface density preference</small></span>'
      + '<span class="preview-list-row"><b>row two</b><small>static sample quantities only</small></span>'
      + '</div>';
    /* Compact side-by-side: the same miniature list under every meaningful density and
       spacing preset. Each cell scopes exactly the ONE token its dimension's root rules
       own — density cells the panel inset (--pad; comfortable mirrors the root default),
       spacing cells the rhythm (--gap, all three presets stated, standard included) —
       never the other dimension's token, so the sample rides the shared token system
       and cannot present a spacing some density would override. Static literals. */
    const compareCell = (label, value, scope) => '<div class="preset-compare-cell" style="' + scope + '">'
      + '<span class="meta">' + esc(label) + ' · ' + esc(value) + '</span>' + sampleList + '</div>';
    const presetCompare = '<div class="preset-compare" aria-label="Density and spacing preset comparison (static)">'
      + '<span class="meta">Same sample list under each preset — density sets the panel inset (--pad), spacing sets the rhythm (--gap); the live interface follows the same tokens. Static sample.</span>'
      + '<div class="preset-compare-row">'
      + compareCell('Compact', 'density=compact', '--pad:14px')
      + compareCell('Comfortable', 'density=comfortable', '--pad:18px')
      + compareCell('Spacious', 'density=spacious', '--pad:22px')
      + '</div><div class="preset-compare-row">'
      + compareCell('Tight', 'spacing=tight', '--gap:10px')
      + compareCell('Standard', 'spacing=standard', '--gap:14px')
      + compareCell('Relaxed', 'spacing=relaxed', '--gap:19px')
      + '</div></div>';
    return '<div class="page-stack"><div class="subhead"><span class="small">Global appearance &amp; display preferences · allowlisted values only'
      + (demo ? ' ' + modeTag('demo') : '') + '</span>'
      + button('Reset appearance', 'reset-prefs', '', 'small') + '</div>'
      + '<div class="grid g2 fill"><section class="panel preferences">' + head('Global appearance')
      + rows.map(([id, a, b]) => select(id, a, b)).join('')
      + '<div class="scope-note" id="preference-note" aria-live="polite">Presentation values persist to localStorage under one allowlisted key; storage failures fall back to in-session values. No operational data, account settings or credentials are stored, and mode is never persisted.</div>'
      + '<div class="meta" id="storage-state" data-storage="available">Preferences persist to localStorage under one allowlisted key.</div>'
      + '<div class="meta" id="tz-resolved">System resolves to ' + esc(D.systemTimeZone()) + ' (host zone, read only at display time)</div>'
      + '</section>'
      + '<section class="panel preview-panel" id="live-appearance-preview">' + head('Live appearance preview',
        '<span class="mode-tag">UI EXAMPLE / STATIC PRESENTATION DATA</span>')
      + '<div class="preview-canvas">'
      + '<div class="preview-surface">'
      + '<h3 class="preview-heading">Sample heading — workspace reading</h3>'
      + '<p class="preview-body">Body copy sample: measured readings draw measured geometry, and everything unobserved draws the hatched unknown.</p>'
      + '<p class="preview-secondary">Secondary note sample: a connection is never freshness, and a known zero stays a zero.</p>'
      + '<p class="preview-mono">mono metadata sample · static</p>'
      + '<div class="preview-controls">'
      + '<label class="preview-control"><span>Label + control sample</span><select aria-label="Sample select (static)"><option>sample option</option><option>sample option two</option></select></label>'
      + '<button type="button" class="preview-hover-sample">Hover / focus motion sample</button>'
      + '</div>'
      + '<div aria-label="Miniature list sample (static)">' + sampleList + '</div>'
      + '</div>'
      + '<div class="preview-presets" aria-label="Tone preset comparison (static)">'
      + '<div class="preset-card preset-black' + current('black') + '"><i class="preset-swatch" aria-hidden="true"></i><b>Pure black</b><span>canvas #000 · surface #0b0b0b</span></div>'
      + '<div class="preset-card preset-graphite' + current('graphite') + '"><i class="preset-swatch" aria-hidden="true"></i><b>Graphite</b><span>canvas #080808 · surface #111</span></div>'
      + '<div class="preset-card preset-soft' + current('soft') + '"><i class="preset-swatch" aria-hidden="true"></i><b>Soft black</b><span>canvas #0e0e0e · surface #141414</span></div>'
      + '</div>'
      + presetCompare
      + '<div class="preview-charts" aria-label="Chart density sample (static)">'
      + '<div class="preview-chart-block"><span class="meta">sample ring · 6 of 12 · static, not a reading</span>' + ring(6, 12, 'sm') + '</div>'
      + '<div class="preview-chart-block"><span class="meta">segmented bar · static sample distribution</span>' + segments({ completed: 6, queued: 4, blocked: 2 }) + '</div>'
      + '<div class="preview-chart-block preview-histogram"><span class="meta">compact chart · static sample series</span>' + histogram([2, 5, 3, 7, 4, 6], ['sample 1', 'sample 2', 'sample 3', 'sample 4', 'sample 5', 'sample 6']) + '</div>'
      + '</div>'
      + '<div class="secondary-chart preview-detail"><span class="meta">secondary detail marker · static sample — the only element graph density may hide; essential charts stay visible</span></div>'
      + '<div class="preview-timestamp">'
      + '<span class="meta">Fixed sample moment · ' + esc(SAMPLE_MOMENT_ISO) + '</span>'
      + '<b>exact: ' + esc(D.formatTime(SAMPLE_MOMENT_ISO, prefs.tz)) + '</b>'
      + '<b>compact: ' + esc(D.compactTime(SAMPLE_MOMENT_ISO, prefs.tz)) + '</b>'
      + '</div>'
      + '<div class="preview-rail-sample" aria-label="Rail sample (static)">'
      + '<span class="meta">rail sample · ' + esc(prefs.rail) + ' — the live rail follows the same value</span>'
      + '<div class="preview-rail">' + railItems + '</div>'
      + '</div>'
      + '</div>'
      + '<div class="scope-note">This preview is presentation-only. Every value in it is a static literal of the settings surface — UI EXAMPLE / STATIC PRESENTATION DATA — isolated from the runtime: no snapshot row, domain count or domain percentage feeds it, its sample quantities (6 of 12, 2/5/3/7/4/6) never enter any reading, and no sample here is a mission or release completion. Motion: the hover/focus sample animates only while motion is system and the OS allows it; reduce keeps it static.</div>'
      + '</section></div>'
      /* The former "Shared component system" sample panel (an 18/36 ring, chips and raw
         swatches) is removed: it duplicated what the marked preview above already shows
         and its 18/36 ring could read as a REAL mission completion. Computed tokens
         (a real readback of the applied CSS, not a sample), the appearance preview and
         the compact accessibility panel are what this page keeps. */
      + '<div class="grid g2"><section class="panel">' + head('Computed global tokens', chip('readback'))
      + '<div class="token-grid" id="token-grid"></div>'
      + '<div class="meta">Values are read back from the computed CSS the browser actually applied after every render and preference change — never from a hardcoded token table. Actual applied geometry (panel padding, stack row gap, chart height, graph detail visibility, resolved secondary text and the live sidebar width), not the stored preference strings.</div>'
      + '</section>'
      + '<section class="panel">' + head('Accessibility & interaction defaults') + '<div class="stat-grid">'
      + stat('Keyboard', 'Visible focus', 'rail links keep labels when collapsed')
      + stat('Dialogs', 'Escape / close', 'focus returns to the opener')
      + stat('Motion', 'Reduced supported', 'OS setting or explicit preference — never weakened')
      + stat('Touch', '44px floors', 'navigation and controls on small screens')
      + '</div></section></div></div>';
  }

  global.MCComponents = {
    esc, fmt, icon, glyph, chip, modeTag, head, arrow, fact, stat, properties, route, button,
    ring, ringLabelPlan, fitRingLabels, bar, segments, histogram, etaBand, etaText, unavailable, observedNotice,
    connPill, healthSection, heatmap, gitStrip, freshnessChip, monthLabels,
    appearanceSettings, SAMPLE_MOMENT_ISO,
  };
})(typeof window !== 'undefined' ? window : globalThis);
