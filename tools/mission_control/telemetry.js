'use strict';
/* Mission Control — telemetry adapter: one fetch + one EventSource, nothing else.
 *
 * REAL (the default) consumes the existing read-only live pipeline exactly as the frozen
 * interface states: a single GET /api/snapshot for the first frame, then a single
 * EventSource('/events') subscription shared by every update. There is no second data
 * authority, no polling loop beside the stream, and no duplicate subscription on mode
 * switches. DEMO consults only the local frozen fixture through the SAME validation path and
 * never touches fetch, EventSource or any network API: no fixture value ever reaches a real
 * record, dispatch or provider — and no REAL payload ever reaches the DEMO view.
 *
 * EVERY asynchronous continuation is fenced by a single monotonically increasing
 * `generation` counter plus the disposal flag. A generation is minted exactly when a new
 * authority starts (start/retry/setMode/dispose); any fetch resolution, stream callback or
 * timer fire from an older generation is dropped before it can publish data, change the
 * transport pill or open a stream. This is what makes the deferred-fetch race impossible:
 * start REAL → switch DEMO while pending → the old fetch resolves into a dead generation and
 * publishes nothing, while `setMode` already cleared the last valid data so no REAL frame
 * survives under the synthetic label. The same fence guards the stream: a closed stream's
 * callbacks reference the dead generation and the retired `es` instance, so exactly one
 * subscription is ever alive per controller.
 *
 * Transport state (connecting / live / reconnecting / offline / demo) is reported separately
 * from every source's own freshness verdicts — a page can be live while a source is stale,
 * and a fresh source can sit behind a reconnecting stream. A malformed or oversized payload
 * keeps the LAST VALID snapshot and raises an explicit data-quality notice instead of
 * rendering a healthy-looking empty.
 *
 * The fetch, EventSource, timer and storage collaborators are injectable so the Node oracles
 * can drive the production code paths without a browser, socket or network.
 */
(function (global) {
  const D = global.MCDomain;
  const SNAPSHOT_URL = '/api/snapshot';
  const EVENTS_URL = '/events';
  const MAX_PAYLOAD_CHARS = D.LIMITS.snapshotBytes;

  function create(opts) {
    const options = opts || {};
    const fetchImpl = options.fetch || (typeof fetch !== 'undefined' ? fetch.bind(global) : null);
    const EventSourceImpl = options.eventSource || (typeof EventSource !== 'undefined' ? EventSource : null);
    /* Native Window timers are receiver-sensitive: capturing them as plain-object methods
       makes every later timers.setTimeout(...) / timers.clearTimeout(...) an off-receiver
       call that throws "Illegal invocation" / "Can only call Window.setTimeout on instances
       of Window" the moment the DEFAULT retry path runs in a real browser, so a rejected
       fetch never gets its retry and dispose never cancels one. Bind each default wrapper to
       the same global this module was handed, so BOTH timers keep their Window receiver.
       A supplied options.timers collaborator is used exactly as given, receiver untouched. */
    const timers = options.timers || {
      setTimeout: setTimeout.bind(global),
      clearTimeout: clearTimeout.bind(global),
    };
    const now = options.now || (typeof Date !== 'undefined' ? () => Date.now() : null);
    const fixture = options.fixture || (global.MCFixture ? global.MCFixture.snapshot : null);

    let mode = options.mode === 'demo' ? 'demo' : 'real';
    let es = null;                 /* the one EventSource, when a stream is open */
    let retryTimer = null;
    let backoffMs = 1000;
    let disposed = true;           /* nothing runs until start() */
    let generation = 0;            /* the fence: only the current generation may publish */
    let lastValid = null;          /* last validated snapshot of the CURRENT mode only */
    const stats = { fetches: 0, eventSourcesOpened: 0, eventSourcesClosed: 0, framesAccepted: 0, framesRefused: 0, modeSwitches: 0, staleCallbacksDropped: 0 };

    const onSnapshot = options.onSnapshot || function () {};
    const onTransport = options.onTransport || function () {};
    const onQuality = options.onQuality || function () {};

    /* Any callback from a generation that is no longer current is dead: it belongs to a
       disposed controller, a switched mode, a retried connection or a closed stream. */
    const dead = (gen) => gen !== generation;
    const drop = (gen) => { stats.staleCallbacksDropped++; return true; };
    function transport(state, label, detail) { if (!disposed) onTransport(state, label, detail); }

    /* --- intake: validate, keep the last good frame on refusal ----------------------- */
    function intake(raw, via) {
      let text = typeof raw === 'string' ? raw : String(raw == null ? '' : raw);
      if (text.length > MAX_PAYLOAD_CHARS) {
        stats.framesRefused++;
        onQuality('ignored an oversized ' + via + ' payload (' + text.length + ' chars); last valid data retained');
        return false;
      }
      let parsed;
      try { parsed = JSON.parse(text); } catch (e) {
        stats.framesRefused++;
        onQuality('ignored an unparseable ' + via + ' payload; last valid data retained');
        return false;
      }
      const verdict = D.validateSnapshot(parsed, now ? now() : null); /* a clock only for future-moment refusal, injectable for oracles */
      if (!verdict.ok) {
        stats.framesRefused++;
        onQuality('ignored a malformed ' + via + ' snapshot (' + verdict.reason + '); last valid data retained');
        return false;
      }
      stats.framesAccepted++;
      lastValid = verdict.snapshot;
      onQuality(null);
      onSnapshot(verdict.snapshot);
      return true;
    }

    /* --- the stream ------------------------------------------------------------------ */
    function closeStream() {
      if (es) {
        try { es.close(); } catch (e) { /* already gone */ }
        stats.eventSourcesClosed++;
        es = null;
      }
    }
    function scheduleRetry() {
      if (disposed || retryTimer != null) return;
      const gen = generation;
      const wait = backoffMs;
      backoffMs = Math.min(backoffMs * 2, 15000);
      retryTimer = timers.setTimeout(() => {
        retryTimer = null;
        if (disposed || dead(gen)) return;   /* a retry scheduled by a dead authority never fires */
        if (lastValid) startStream(); else startReal();
      }, wait);
    }
    function startStream() {
      if (disposed || es) return;              /* never a second subscription */
      const gen = generation;
      if (!EventSourceImpl) { transport('offline', 'Stream unavailable', 'EventSource is not provided'); scheduleRetry(); return; }
      let stream;
      try { stream = new EventSourceImpl(EVENTS_URL); } catch (e) {
        es = null; transport('offline', 'Stream unavailable', String(e && e.message || e)); scheduleRetry(); return;
      }
      if (disposed || dead(gen)) {            /* the mode changed while the constructor ran */
        try { stream.close(); } catch (e) { /* nothing */ }
        return;
      }
      es = stream;
      stats.eventSourcesOpened++;
      stream.addEventListener('open', () => {
        if (disposed || dead(gen) || stream !== es) return drop(gen);
        backoffMs = 1000;
        transport('live', 'Live', 'stream open');
      });
      stream.addEventListener('snapshot', (ev) => {
        if (disposed || dead(gen) || stream !== es) return drop(gen);
        const accepted = intake(ev && ev.data, 'event');
        if (accepted) transport('live', 'Live', 'stream frame validated');
      });
      stream.addEventListener('error', () => {
        if (disposed || dead(gen) || stream !== es) return drop(gen);
        const readyState = stream.readyState;
        const CLOSED = (EventSourceImpl && EventSourceImpl.CLOSED) != null ? EventSourceImpl.CLOSED : 3;
        if (readyState === CLOSED) {
          if (stream === es) { closeStream(); }
          transport('offline', 'Connection lost', 'stream closed; retrying with backoff');
          scheduleRetry();
        } else {
          transport('reconnecting', 'Reconnecting', 'stream retrying; last observed data retained');
        }
      });
    }
    function startReal() {
      if (disposed) return;
      const gen = generation;
      transport('connecting', 'Connecting', 'requesting ' + SNAPSHOT_URL);
      if (!fetchImpl) { transport('offline', 'Connection unavailable', 'no fetch collaborator is available'); return; }
      stats.fetches++;
      Promise.resolve().then(() => (disposed || dead(gen) ? null : fetchImpl(SNAPSHOT_URL, { cache: 'no-store', headers: { Accept: 'application/json' } })))
        .then((res) => {
          if (disposed || dead(gen)) return drop(gen);   /* e.g. the user switched to DEMO */
          if (!res || !res.ok) throw new Error('HTTP ' + (res && res.status));
          return res.text();
        })
        .then((text) => {
          if (disposed || dead(gen)) return drop(gen);   /* a REAL frame never lands under DEMO */
          const accepted = intake(text, 'HTTP');
          if (!accepted && !lastValid) { transport('error', 'Data unavailable', 'initial snapshot rejected'); return; }
          transport('live', 'Live', accepted ? 'connected' : 'last valid snapshot retained');
          startStream();
        })
        .catch((err) => {
          if (disposed || dead(gen)) return drop(gen);
          transport('offline', 'Connection unavailable', String(err && err.message || err));
          scheduleRetry();
        });
    }
    function startDemo() {
      if (!fixture) { onQuality('the DEMO fixture is not available in this build'); return; }
      const ok = intake(JSON.stringify(fixture()), 'demo fixture');
      if (ok) transport('demo', 'DEMO', 'local synthetic fixture · no connection made');
    }

    /* Kill every in-flight authority: retire the generation, close the stream, drop timers.
       Called by setMode, retry and dispose — the single place a new authority is minted. */
    function retire() {
      generation++;               /* every pending callback of the old authority dies here */
      closeStream();
      if (retryTimer != null) { timers.clearTimeout(retryTimer); retryTimer = null; }
    }

    /* --- controller surface ----------------------------------------------------------- */
    const controller = {
      stats,
      mode: () => mode,
      snapshot: () => lastValid,
      start() {
        retire();
        disposed = false;
        if (mode === 'demo') startDemo(); else startReal();
      },
      setMode(next) {
        const target = next === 'demo' ? 'demo' : 'real';
        if (target === mode && !disposed && (lastValid != null || stats.fetches || stats.eventSourcesOpened)) return; /* no-op switch */
        stats.modeSwitches++;
        /* retire everything first: exactly one authority, never two subscriptions, and the
           old mode's data is cleared IMMEDIATELY so no REAL frame survives under DEMO. */
        retire();
        mode = target; backoffMs = 1000; disposed = false; lastValid = null;
        onQuality(null);
        onSnapshot(null);         /* the view drops the previous mode's data at once */
        if (mode === 'demo') startDemo(); else startReal();
      },
      retry() {
        if (mode === 'demo') return;
        retire();
        disposed = false;
        backoffMs = 1000;
        startReal();
      },
      dispose() {
        retire();
        disposed = true;
      },
    };
    return controller;
  }

  global.MCTelemetry = { create, SNAPSHOT_URL, EVENTS_URL };
})(typeof window !== 'undefined' ? window : globalThis);
