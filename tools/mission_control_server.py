"""The Mission Control server — the existing dashboard transport, composed.

This entrypoint does not replace `tools/live_dashboard.py`; it SUBCLASSES and
COMPOSES it. The verified transport stays the engine:

*   the OBSERVER is `live_dashboard.DashboardObserver`, subclassed once: the
    same single thread, the same one-cache-per-project, the same
    signature/deadline/floor re-derivation budget, the same degraded-registry
    behaviour. The subclass only EXTENDS the published snapshot with three
    additive per-project fields — the validated `mission` and `coordination`
    readings from `mission_control_projection` (read from the CACHED owning
    record's evidence, never a re-read of a record the owner refused) and the
    optional cached `git` reading from `mission_control_git`. No second
    writer, no scheduler, no second durable event store, and no new source
    read: the extension reads what the base loop already cached.
*   the HTTP/SSE surface is `live_dashboard.LiveDashboardHandler`, subclassed:
    the same `/api/snapshot` and `/events` contracts, the same SSE frame and
    heartbeat semantics, the same `rp-live-dashboard-1` base schema and base
    fields — all unchanged. What is added is one fixed static allowlist
    (`/mc/…` plus the root page) served from `tools/mission_control`, the
    frontend worker's directory, which this server treats as untrusted input:
    a request never names a path, the route table is a fixed map, and every
    asset is opened through the pack's no-follow, descriptor-anchored bounded
    reader — so a symbolic link (leaf, middle, or a retargeted asset root), a
    FIFO, a directory, an oversized file, an encoded path or a traversal is a
    refusal, never a read of what it points at.
*   security is only ever tightened: Host validation happens BEFORE any route
    or asset decision, the server is GET-only on 127.0.0.1, no CORS header is
    sent, and the mission control page is served under a TIGHTER content
    security policy than the bundled dashboard — `script-src 'self'`, with no
    inline script at all — because the new UI is delivered as separate files.
    The legacy server's own behaviour, page and routes are untouched.

The revision stays a CONTENT signature: the base digest rule is reused over
the extended snapshot with the extension readings' clock-only `age_seconds`
fields stripped, so a snapshot whose only movement is the observation clock
keeps its revision, and a meaningful change in any additive field mints a new
one.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import live_dashboard
import mission_control_git
import mission_control_projection
from errors import PreconditionError

__all__ = [
    "MC_ASSET_NAMES",
    "MC_ROUTES",
    "ROUTES",
    "MAX_ASSET_BYTES",
    "MISSION_CSP",
    "CONTENT_TYPES",
    "route_request",
    "admitted_route",
    "read_mc_asset",
    "MissionControlObserver",
    "MissionControlHandler",
    "make_server",
    "serve",
    "main",
]

#: The fixed `/mc/` allowlist — exactly the files the frontend worker owns.
#: A route is one of these literal strings or it does not exist: there is no
#: directory behind `/mc/`, nothing to traverse into, and no name a request
#: supplies is ever used to build a path.
MC_ASSET_NAMES = ("tokens.css", "fixture.js", "domain.js", "telemetry.js",
                  "components.js", "pages.js", "app.js", "icon.svg")
MC_ROUTES = tuple(f"/mc/{name}" for name in MC_ASSET_NAMES)

#: Every route this server answers: the base transport's three, byte-exact,
#: plus the fixed allowlist. Compared BEFORE any decoding, so `/%2e%2e/`,
#: `/mc/%61pp.js` and `/mc/../x` are all simply unknown.
ROUTES = tuple(live_dashboard.ROUTES) + MC_ROUTES

#: One asset past this size is refused, not served truncated.
MAX_ASSET_BYTES = 2 * 1024 * 1024

#: The CSP for the mission control page and its assets. The base dashboard's
#: policy allowed inline script because it is one self-contained file; the new
#: UI ships as separate assets, so `script-src` tightens to `'self'` alone —
#: no inline script anywhere. Nothing else is loosened: no framing, no
#: connect beyond this origin, no CORS header anywhere in this server.
MISSION_CSP = ("default-src 'none'; script-src 'self'; "
               "style-src 'self' 'unsafe-inline'; connect-src 'self'; "
               "img-src 'self' data:; font-src 'self'; base-uri 'none'; "
               "form-action 'none'; frame-ancestors 'none'")

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
}

#: The extension fields the observer adds per project, and the clock-only
#: field inside each that the content revision strips — the same rule the base
#: snapshot holds for its own ages: the AGE moves with the observation clock
#: alone, while the freshness VERDICT crossing a horizon is content.
EXTENSION_FIELDS = ("mission", "coordination", "git")

_NO_GIT_REASON = ("no --git-config was supplied, so no git reading exists — which is "
                  "not the same as a measured zero")


# --- routing: exact strings, host first ------------------------------------------------


def route_request(method: str, raw_path: str) -> tuple:
    """Map a request to one of this server's routes, or name the refusal.

    `live_dashboard.route_request`'s rule, extended by the fixed allowlist:
    the path is compared EXACTLY, query string aside, before any decoding, so
    an encoded path is simply unknown and there is no filesystem behind any
    unknown route for a traversal to reach. Only GET is answered.
    """
    route = urlsplit(raw_path).path
    if method != "GET":
        return "", "method-not-allowed"
    if route in ROUTES:
        return route, ""
    return "", "not-found"


def admitted_route(method: str, raw_path: str, host_header: "str | None",
                   port: int) -> tuple:
    """`(route, refusal_sentence, status)` — the whole admission decision,
    Host validation FIRST, as a pure function a test can hold.

    A request whose Host does not name this loopback server on this port is
    refused 400 before any route — and therefore before any asset — is
    considered: that ordering is the DNS-rebinding defence, and an asset map
    must never sit in front of it."""
    if not live_dashboard.host_allowed(host_header, port):
        return "", "this server answers loopback requests only", 400
    route, problem = route_request(method, raw_path)
    if problem == "method-not-allowed":
        return "", "this server answers GET only", 405
    if problem == "not-found":
        return "", "no such route", 404
    return route, "", 0


# --- the fixed asset map ---------------------------------------------------------------


def read_mc_asset(assets_root: "str | Path", name: str,
                  limit: int = MAX_ASSET_BYTES) -> str:
    """One allowlisted asset's text, or a named refusal.

    `name` is never taken from a request — it is one of `MC_ASSET_NAMES`,
    chosen by the fixed route map. The read is the pack's boundary reader
    (`live_dashboard._read_bounded_within`): every component is opened
    NO-FOLLOW from a descriptor anchored at the asset root — the anchor open
    carries `O_NOFOLLOW` too, so a retargeted root is a refusal, not a moved
    boundary — and the leaf is refused by its own descriptor's metadata when
    it is a FIFO, socket or directory, and capped at `limit` bytes by the
    read itself, never by a prior `stat`."""
    return live_dashboard._read_bounded_within(
        Path(assets_root), (name,), limit, what=f"the mission control asset {name}")


# --- the observer: the base loop, extended at publish ----------------------------------


def _strip_extension_ages(snapshot: dict) -> dict:
    """The snapshot with the extension readings' clock-only age fields
    removed — a shallow structural copy, the same discipline as
    `live_dashboard._volatile_stripped`, so the base digest rule can be reused
    over the extended snapshot without the observation clock minting a new
    revision every second."""
    trimmed = dict(snapshot)
    projects = []
    for project in snapshot.get("projects", []):
        row = dict(project)
        for field in EXTENSION_FIELDS:
            reading = row.get(field)
            if isinstance(reading, dict) and "age_seconds" in reading:
                kept = dict(reading)
                kept.pop("age_seconds", None)
                row[field] = kept
        projects.append(row)
    trimmed["projects"] = projects
    return trimmed


class MissionControlObserver(live_dashboard.DashboardObserver):
    """The base observer with three additive per-project fields, published
    through the same single loop, cache and condition.

    The extension reads the CACHED record only (`self._cache[project].record`)
    — it never re-derives, never re-reads a record the owning loader refused,
    and never adds a second authority. The optional Git observatory is
    refreshed on the observer's own publish cadence at its own floor (at least
    sixty seconds), so serving a browser or SSE request never triggers a git
    invocation."""

    def __init__(self, registry_path, *, interval: float = 1.0,
                 stale_after: float = 3600.0, derive_floor: float = 5.0,
                 clock=time.time, git_observatory=None,
                 git_config_warnings: "tuple[str, ...] | None" = None) -> None:
        super().__init__(registry_path, interval=interval, stale_after=stale_after,
                         derive_floor=derive_floor, clock=clock)
        self.git_observatory = git_observatory
        self.git_config_warnings = tuple(git_config_warnings or ())

    def _extend(self, snapshot: dict, now_epoch: float) -> dict:
        """Add the three additive fields to every project row, in place.

        Called only from `_publish`, on the observer's own thread, over the
        snapshot the base loop just built — including a degraded one, whose
        rows are the last known readings and keep their additive fields for
        the same reason they keep their states: old evidence is labelled, not
        retimestamped and not dropped."""
        for project in snapshot.get("projects", []):
            project_id = project.get("id")
            cache = self._cache.get(project_id)
            record = cache.record if cache is not None else None
            warnings = project.setdefault("warnings", [])
            if not isinstance(warnings, list):
                warnings = project["warnings"] = []
            project["mission"] = mission_control_projection.mission_reading(
                record, stale_after=self.stale_after, now_epoch=now_epoch,
                warnings=warnings)
            project["coordination"] = mission_control_projection.coordination_reading(
                record, stale_after=self.stale_after, now_epoch=now_epoch,
                warnings=warnings)
            # The base snapshot's own warning bound stays the bound: appending
            # cannot quietly grow it past what the base contract holds.
            project["warnings"] = [live_dashboard._clip(w) for w in warnings][:16]
            if self.git_observatory is not None:
                self.git_observatory.maybe_refresh(now_epoch)
                project["git"] = self.git_observatory.reading_for(
                    project_id, now_epoch=now_epoch)
            else:
                project["git"] = mission_control_git.unavailable_reading(_NO_GIT_REASON)
        if self.git_config_warnings:
            notes = snapshot.setdefault("warnings", [])
            if isinstance(notes, list):
                snapshot["warnings"] = [live_dashboard._clip(w) for w in (
                    list(notes) + list(self.git_config_warnings))][:32]
        return snapshot

    def _publish(self, snapshot: dict) -> str:
        """Extend, stamp the content revision over the extended snapshot, and
        swap it in — the base `_publish`'s one-place swap, with the digest
        computed after the additive fields are attached and their clock-only
        ages stripped, so the SSE `id:` line stays a content id."""
        observed_at = snapshot.get("observed_at")
        try:
            now_epoch = datetime.fromisoformat(str(observed_at)).timestamp()
        except ValueError:
            now_epoch = self.clock()
        self._extend(snapshot, now_epoch)
        snapshot["revision"] = live_dashboard.revision_of(_strip_extension_ages(snapshot))
        with self._condition:
            previous = self._latest["revision"] if self._latest else None
            self._latest = snapshot
            if previous != snapshot["revision"]:
                self._condition.notify_all()
        return snapshot["revision"]


# --- the handler: the base surface, plus the fixed allowlist ---------------------------


class MissionControlHandler(live_dashboard.LiveDashboardHandler):
    """The base handler with one addition: the fixed `/mc/` asset map and a
    root page served from the frontend worker's directory. Everything the
    base owns — `/api/snapshot`, `/events`, the SSE slots, the method
    refusals, the no-CORS policy — is inherited unchanged."""

    server_version = "rp-mission-control/1"

    @property
    def assets_dir(self) -> "Path | None":
        return getattr(self.server, "assets_dir", None)

    def _serve_asset(self, body: bytes, content_type: str) -> None:
        """`_serve_bytes` under the TIGHTENED policy: the mission control page
        and its assets are served with `script-src 'self'` and no inline
        script at all. No header the base sends is dropped."""
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", MISSION_CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _dashboard_page(self) -> None:
        """`GET /` serves exactly `mission_control/index.html` — one fixed
        file from the frontend worker's directory, never a directory, never a
        path anyone asked for. A missing or refused page is 503 with a
        sentence; `--once` never reads it at all."""
        root = self.assets_dir
        if root is None:
            self._refuse(503, "the mission control assets are not configured")
            return
        try:
            text = read_mc_asset(root, "index.html")
        except live_dashboard.PreconditionError as exc:
            self._refuse(503, f"index.html was refused: {exc.cause}")
            return
        except UnicodeDecodeError:
            self._refuse(503, "index.html is not UTF-8 text")
            return
        except OSError as exc:
            self._refuse(503, f"index.html could not be read ({type(exc).__name__})")
            return
        self._serve_asset(text.encode("utf-8"), CONTENT_TYPES[".html"])

    def _mc_asset(self, name: str) -> None:
        """One fixed allowlist asset. The name comes from the ROUTE MAP, never
        from the request; the read is the no-follow bounded reader, so a
        symlink, FIFO, directory or oversized file is a refusal."""
        root = self.assets_dir
        if root is None or name not in MC_ASSET_NAMES:
            self._refuse(404, "no such route")
            return
        try:
            text = read_mc_asset(root, name)
        except live_dashboard.PreconditionError as exc:
            self._refuse(503, f"the asset {name} was refused: {exc.cause}")
            return
        except UnicodeDecodeError:
            self._refuse(503, f"the asset {name} is not UTF-8 text")
            return
        except OSError as exc:
            self._refuse(503, f"the asset {name} could not be read "
                              f"({type(exc).__name__})")
            return
        suffix = Path(name).suffix
        self._serve_asset(text.encode("utf-8"),
                          CONTENT_TYPES.get(suffix, "text/plain; charset=utf-8"))

    def do_GET(self) -> None:
        route, refusal, status = admitted_route(
            self.command, self.path, self.headers.get("Host"), self.dashboard_port)
        if refusal:
            self._refuse(status, refusal, allow="GET" if status == 405 else "")
            return
        if route == "/":
            self._dashboard_page()
            return
        if route.startswith("/mc/"):
            self._mc_asset(route[len("/mc/"):])
            return
        if route == "/api/snapshot":
            self._api_snapshot()
            return
        if route == "/events":
            self._events()
            return
        self._refuse(404, "no such route")


def make_server(observer: MissionControlObserver, *, port: int,
                assets_dir: "str | Path | None" = None) -> ThreadingHTTPServer:
    """Build (and bind) the loopback mission control server.

    The same wiring the base `make_server` performs — observer, port, SSE
    slots, stop event — on a handler that also knows the fixed asset map.
    Binding happens here, once, on 127.0.0.1 only; there is no flag that
    points this server anywhere else."""
    if not (isinstance(port, int) and 1 <= port <= 65535):
        raise PreconditionError("--port is a loopback port number", found=repr(port))
    if assets_dir is None:
        assets_dir = Path(__file__).resolve().parent / "mission_control"
    server = ThreadingHTTPServer(("127.0.0.1", port), MissionControlHandler)
    server.daemon_threads = True
    server.observer = observer  # type: ignore[attr-defined]
    server.dashboard_port = port  # type: ignore[attr-defined]
    # The base page attribute stays None: this server's root is the mission
    # control index, never the legacy dashboard.html.
    server.html_path = None  # type: ignore[attr-defined]
    server.sse_slots = threading.BoundedSemaphore(live_dashboard.MAX_SSE_CLIENTS)  # type: ignore[attr-defined]
    server.stop_event = threading.Event()  # type: ignore[attr-defined]
    server.assets_dir = Path(assets_dir)  # type: ignore[attr-defined]
    return server


def serve(observer: MissionControlObserver, *, port: int,
          assets_dir: "str | Path | None" = None) -> int:
    """Run the server until TERM or INT — the base `serve`'s shape, on this
    module's own server, so the base function and its handler stay untouched."""
    import signal

    server = make_server(observer, port=port, assets_dir=assets_dir)
    stop = server.stop_event  # type: ignore[attr-defined]
    observer_stop = threading.Event()

    def _stop(signum, frame) -> None:
        stop.set()
        observer_stop.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    watcher = threading.Thread(target=observer.run, args=(observer_stop,), daemon=True)
    watcher.start()
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        stop.set()
        observer_stop.set()
        server.server_close()
        watcher.join(timeout=2.0)
    return 0


# --- the command line ------------------------------------------------------------------


def _cli(argv: list) -> int:
    """Run the mission control server.

    Usage: ``mission_control_server.py --registry REGISTRY [--port PORT]
                                         [--git-config CONFIG] [--once]
                                         [--interval SECONDS] [--stale-after SECONDS]
                                         [--assets-dir DIR]``

    ``--once`` prints one extended snapshot as JSON and exits — no server, no
    socket, no page and no git invocation beyond one bounded observation of
    each configured repository. Without ``--once`` this serves the mission
    control UI, the snapshot and the SSE stream on 127.0.0.1 until TERM or
    INT. Exit status: ``0`` success, ``2`` a refusal (reported, not a
    traceback)."""
    parser = argparse.ArgumentParser(
        prog="mission_control_server.py",
        description="Local read-only Mission Control: the live dashboard transport, "
                    "composed with validated mission/coordination evidence, optional "
                    "explicit-config git observability, and the fixed /mc/ asset "
                    "allowlist.",
    )
    parser.add_argument("--registry", required=True, metavar="REGISTRY",
                        help="path to the project registry (a JSON file with a projects "
                             "list)")
    parser.add_argument("--port", type=int, default=8788, metavar="PORT",
                        help="loopback port to serve on (default 8788)")
    parser.add_argument("--interval", type=float, default=1.0, metavar="SECONDS",
                        help="source observation interval (default 1)")
    parser.add_argument("--stale-after", type=float, default=3600.0, metavar="SECONDS",
                        help="age at which a project's reading is STALE (default 3600)")
    parser.add_argument("--derive-floor", type=float, default=5.0, metavar="SECONDS",
                        help="longest time between full re-derivations of one project "
                             "(default 5)")
    parser.add_argument("--git-config", default=None, metavar="CONFIG",
                        help="optional explicit git allowlist config; without it the git "
                             "reading is UNAVAILABLE, never zero")
    parser.add_argument("--assets-dir", default=None, metavar="DIR",
                        help="directory holding index.html and the fixed /mc/ assets "
                             "(default: the sibling mission_control directory)")
    parser.add_argument("--once", action="store_true",
                        help="print one snapshot as JSON and exit; no server, no socket, "
                             "no page")
    args = parser.parse_args(argv)

    if not Path(args.registry).is_file():
        raise PreconditionError("the registry named on the command line is not a file",
                                path=str(args.registry))
    if not (1 <= args.port <= 65535):
        raise PreconditionError("--port is a loopback port number", found=repr(args.port))
    if not (args.interval > 0 and args.interval <= 60):
        raise PreconditionError("--interval is a number of seconds between 0 and 60",
                                found=repr(args.interval))
    if not (args.stale_after > 0):
        raise PreconditionError("--stale-after is a positive number of seconds",
                                found=repr(args.stale_after))

    observatory = None
    git_warnings: tuple = ()
    if args.git_config is not None:
        if not Path(args.git_config).is_file():
            raise PreconditionError("the git config named on the command line is not a "
                                    "file", path=str(args.git_config))
        repositories, git_warnings = mission_control_git.load_git_config(args.git_config)
        observatory = mission_control_git.GitObservatory(repositories)

    observer = MissionControlObserver(
        args.registry, interval=args.interval, stale_after=args.stale_after,
        derive_floor=args.derive_floor, git_observatory=observatory,
        git_config_warnings=git_warnings)
    if args.once:
        print(json.dumps(observer.snapshot(), indent=2, default=str))
        return 0
    return serve(observer, port=args.port,
                 assets_dir=args.assets_dir if args.assets_dir else None)


def main(argv: "list | None" = None) -> int:
    import sys

    from errors import run_cli

    return run_cli(_cli, sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    import sys

    # Run the module, not a second copy of it — the same boundary rule every
    # tool in this pack holds. Imported statically, by name.
    from errors import run_cli
    from mission_control_server import _cli as _entry

    raise SystemExit(run_cli(_entry, sys.argv[1:]))
