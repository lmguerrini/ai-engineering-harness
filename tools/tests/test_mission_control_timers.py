"""Mission Control telemetry — receiver-sensitive DEFAULT timer regression.

The Node oracles always inject fake timer collaborators, so the production
DEFAULT timers path (``options.timers`` absent) was never exercised: capturing
the native Window timers as plain-object methods makes every later
``timers.setTimeout(...)`` / ``timers.clearTimeout(...)`` an off-receiver call
that throws ``Illegal invocation`` / ``Can only call Window.setTimeout on
instances of Window`` in a real browser — so a detached rejected-fetch
controller never retried and never cancelled its retry.

This driver runs the ACTUAL ``telemetry.js`` in Node with the global timers
replaced by Window-like stand-ins that enforce the same receiver contract the
native browser timers enforce. It proves the default wrappers now keep the
Window receiver for BOTH setTimeout and clearTimeout (retry scheduled, retry
genuinely fires, retry cancelled on dispose, backoff bounds intact) and that a
SUPPLIED ``options.timers`` collaborator is still used verbatim with its own
receiver. Control 0 first proves the stand-ins really throw on the old
plain-object capture shape, so a green run is never vacuous.

The native Chromium/WebKit acceptance run is the coordinator's, not this
worker's: nothing here claims a browser was used.
"""

from __future__ import annotations

import pathlib
import re
import subprocess

from node_runtime import node_executable

HERE = pathlib.Path(__file__).resolve().parent
MC = HERE.parent / "mission_control"

_SCRIPT = r"""
'use strict';
/* Window-like stand-in timers: the native browser timers may only be invoked with
   the Window itself as receiver. Any other receiver throws exactly like Chromium's
   "Illegal invocation" / WebKit's "Can only call Window.setTimeout on instances of
   Window". Installed BEFORE the product modules load so their DEFAULT timer capture
   binds to these, then driven deterministically (no wall-clock waits). */
let failures = 0;
let checks = 0;
function ok(cond, rule) { checks++; if (!cond) { failures++; console.error('FAIL: ' + rule); } }
function eq(a, b, rule) { ok(a === b, rule + ' (expected ' + JSON.stringify(b) + ', got ' + JSON.stringify(a) + ')'); }

const windowTimers = { pending: [], nextId: 1, clears: 0 };
globalThis.setTimeout = function (fn, ms) {
  if (this !== globalThis) throw new TypeError('Illegal invocation: Can only call Window.setTimeout on instances of Window');
  const id = windowTimers.nextId++;
  windowTimers.pending.push({ id: id, fn: fn, ms: ms == null ? 0 : ms, cleared: false });
  return id;
};
globalThis.clearTimeout = function (id) {
  if (this !== globalThis) throw new TypeError('Illegal invocation: Can only call Window.clearTimeout on instances of Window');
  windowTimers.clears++;
  const t = windowTimers.pending.find((x) => x.id === id);
  if (t) t.cleared = true;
};

process.on('unhandledRejection', (reason) => {
  failures++; process.exitCode = 1;
  console.error('FAIL: a control left an unhandled rejection: ' + (reason && reason.message ? reason.message : reason));
});

/* control 0: the stand-ins really are receiver-sensitive — the old default capture
   shape ({ setTimeout, clearTimeout } invoked as plain-object methods) must throw,
   otherwise every later green check would be vacuous. */
(function receiverSensitivityIsReal() {
  let threw = null;
  try {
    const plain = { setTimeout: globalThis.setTimeout, clearTimeout: globalThis.clearTimeout };
    plain.setTimeout(function () {}, 0);
  } catch (e) { threw = e; }
  ok(threw instanceof TypeError && /Illegal invocation/.test(String(threw.message)),
    'the Window-like stand-ins must reject the plain-object default capture shape (the shipped bug)');
})();

/* the ACTUAL product modules, loaded AFTER the stand-ins own the global timers */
require(require('path').join('__MC__', 'domain.js'));
require(require('path').join('__MC__', 'telemetry.js'));
const T = globalThis.MCTelemetry;
ok(!!T && typeof T.create === 'function', 'the real telemetry module attaches MCTelemetry.create');

const NOW = 1720000000000;
function make(opts) {
  const seen = { snapshots: [], transports: [], quality: [] };
  const controller = T.create(Object.assign({
    fetch: function () { throw new Error('fetch must be called only through a control'); },
    eventSource: class { constructor() { throw new Error('no stream may be opened by these controls'); } },
    now: function () { return NOW; },
    onSnapshot: function (s) { seen.snapshots.push(s); },
    onTransport: function (state, label, detail) { seen.transports.push({ state: state, label: label, detail: detail }); },
    onQuality: function (n) { seen.quality.push(n); },
  }, opts || {}));
  return { controller: controller, seen: seen };
}
const flush = async function () { for (let i = 0; i < 12; i++) await Promise.resolve(); };
const refuse = function () { return Promise.reject(new Error('network refused')); };

/* control 1: DEFAULT wrappers schedule the retry of a detached rejected-fetch
   controller with the right receiver, and dispose cancels it through the default
   clearTimeout wrapper; a late fire of the cancelled timer is inert. */
async function defaultWrappersScheduleAndCancel() {
  windowTimers.pending.length = 0; windowTimers.clears = 0;
  let calls = 0;
  const made = make({ fetch: function () { calls++; return refuse(); } });
  made.controller.start();          /* no options.timers: the DEFAULT native wrappers are in play */
  await flush();                    /* the rejected fetch resolves through the real catch into scheduleRetry */
  eq(calls, 1, 'the first REAL fetch is issued exactly once');
  eq(windowTimers.pending.length, 1, 'the default setTimeout wrapper schedules the retry — no Illegal invocation');
  eq(windowTimers.pending[0].ms, 1000, 'the default-wrapped retry waits the initial 1000ms backoff');
  ok(made.seen.transports.some(function (t) { return t.state === 'offline'; }),
    'the rejected fetch announces offline before the retry is scheduled');
  made.controller.dispose();        /* retire() -> the default clearTimeout wrapper */
  eq(windowTimers.clears, 1, 'dispose cancels the pending retry through the default clearTimeout wrapper');
  ok(windowTimers.pending[0].cleared, 'the cancelled retry handle is marked cleared');
  windowTimers.pending[0].fn();     /* a late fire of the cancelled timer must be inert */
  await flush();
  eq(calls, 1, 'a disposed controller never retries, even if the cancelled timer fires late');
  eq(made.seen.snapshots.length, 0, 'a detached rejected-fetch controller publishes nothing');
}

/* control 2: the default-wrapped retry is genuinely runnable — it fires, performs
   its own fetch, and the retry bounds (doubling backoff) survive the fix. */
async function defaultWrappedRetryFiresAndBacksOff() {
  windowTimers.pending.length = 0; windowTimers.clears = 0;
  let calls = 0;
  const made = make({ fetch: function () { calls++; return refuse(); } });
  made.controller.start();
  await flush();
  ok(!windowTimers.pending[0].cleared, 'the retry stays scheduled while the controller lives');
  windowTimers.pending[0].fn();     /* the scheduled retry DOES run: its callback is real */
  await flush();
  eq(calls, 2, 'the fired default-wrapped retry performs its own fetch');
  eq(windowTimers.pending.length, 2, 'the second failure schedules the next retry');
  eq(windowTimers.pending[1].ms, 2000, 'the retry backoff doubles through the default wrappers');
  made.controller.dispose();
  ok(windowTimers.pending[1].cleared, 'dispose cancels the second retry as well');
  windowTimers.pending[1].fn();
  await flush();
  eq(calls, 2, 'no third fetch happens after dispose');
}

/* control 3: a SUPPLIED options.timers collaborator is used verbatim — its own
   receiver, its own handles — the fix must not rebind injected collaborators. */
async function suppliedCollaboratorUntouched() {
  const calls = [];
  const supplied = {
    setTimeout: function (fn, ms) {
      if (this !== supplied) throw new TypeError('the supplied setTimeout lost its receiver');
      calls.push(['set', ms]); return 77;
    },
    clearTimeout: function (id) {
      if (this !== supplied) throw new TypeError('the supplied clearTimeout lost its receiver');
      calls.push(['clear', id]);
    },
  };
  const made = make({ fetch: function () { return refuse(); }, timers: supplied });
  made.controller.start();
  await flush();
  eq(JSON.stringify(calls), JSON.stringify([['set', 1000]]),
    'a supplied timers collaborator is invoked verbatim with its own receiver and initial backoff');
  made.controller.dispose();
  eq(JSON.stringify(calls), JSON.stringify([['set', 1000], ['clear', 77]]),
    'cancellation goes to the supplied clearTimeout with the supplied handle');
}

async function main() {
  await defaultWrappersScheduleAndCancel();
  await defaultWrappedRetryFiresAndBacksOff();
  await suppliedCollaboratorUntouched();
  for (let i = 0; i < 12; i++) await Promise.resolve();  /* account late rejection work */
  console.log('checks: ' + checks + ', failures: ' + failures);
  if (failures) { console.error('TIMER REGRESSION FAILED'); process.exit(1); }
  console.log('TIMER REGRESSION PASSED');
}
main().catch(function (err) {
  console.error('FAIL: the timer regression crashed: ' + (err && err.stack ? err.stack : err));
  process.exit(1);
});
"""


def _run_regression() -> subprocess.CompletedProcess:
    return subprocess.run(
        [node_executable(), "-e", _SCRIPT.replace("__MC__", MC.as_posix())],
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_default_native_timers_keep_window_receiver_and_cancel_cleanly() -> None:
    """Default (no injected) timers must be invocable off the plain-object shape.

    Window-like receiver-sensitive stand-ins replace the Node globals before the
    real ``telemetry.js`` loads; the default wrappers must schedule a rejected
    fetch's retry, let it fire, cancel it on dispose, and keep the doubling
    backoff — while supplied collaborators keep their own receiver and handles.
    """
    proc = _run_regression()
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, f"timer regression failed (exit {proc.returncode}):\n{out[-4000:]}"
    assert "TIMER REGRESSION PASSED" in (proc.stdout or ""), out[-4000:]
    match = re.search(r"checks: (\d+), failures: (\d+)", proc.stdout or "")
    assert match, f"summary line missing:\n{out[-2000:]}"
    checks, failures = (int(g) for g in match.groups())
    assert failures == 0, f"{failures} failing timer checks:\n{out[-4000:]}"
    assert checks >= 15, f"expected a substantial receiver-sensitive control set, saw {checks}"
