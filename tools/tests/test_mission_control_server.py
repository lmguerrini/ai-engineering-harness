"""Focused offline tests for the Mission Control server — the composed entry.

No socket is opened anywhere here: the transport decisions are the pure
functions the handler dispatches on, the asset reads go through the same
no-follow bounded reader against a synthetic assets directory, and the
observer is exercised against real continuation fixtures on disk exactly the
way the base dashboard's own tests do. The actual loopback listener, the real
HTTP/SSE round trip and the browser are the coordinator's to run — this
worker's sandbox is network-restricted and stays that way.

What these tests hold the implementation to:

*   the base `rp-live-dashboard-1` contract is INHERITED, not rewritten: the
    same three base routes, the same Host/method/path refusals, the same SSE
    frame carrying the same content revision;
*   the `/mc/` map is a FIXED allowlist: a request never names a file, an
    encoded or traversing path is simply unknown, and an asset that is a
    symlink, a FIFO, a directory, oversized or under a retargeted root is a
    refusal, never a read of what it points at;
*   Host validation happens BEFORE any route or asset decision, and the
    server is GET-only with no CORS header anywhere;
*   the observer is the BASE loop with three additive per-project fields: the
    base snapshot's fields all survive, the extension readings come only from
    the cached owning record's evidence, and the revision stays a CONTENT
    signature over the extended snapshot;
*   the git reading is honestly UNAVAILABLE without a configured observatory
    — never a zero — and an observatory, when present, is consulted on the
    observer's clock, never per request.
"""

import errno
import json
import os
import threading
from datetime import datetime, timezone
from email.message import Message
from pathlib import Path

import pytest

import continuation
import live_dashboard
import mission_control_git as mcg
import mission_control_server as mcs
from errors import PreconditionError

UTC = timezone.utc
T0 = datetime(2026, 10, 20, 12, 0, 0, tzinfo=UTC).timestamp()
PORT = 8788
GOOD_HOST = f"127.0.0.1:{PORT}"


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).isoformat(timespec="seconds")


# --- synthetic sources: a real project record, a real registry, real assets --------------


def _mission_evidence(**overrides) -> dict:
    mission = {
        "schema": "rp-mission-1", "scope": "workstream A",
        "population_id": "ns/ui", "complete": True, "declared_tasks": 1,
        "observed_at": _iso(T0 - 300),
        "capabilities": [{"id": "cap-1", "title": "one", "dependencies": [], "tasks": [
            {"id": "t-1", "title": "first", "state": "verified", "accepted": True,
             "execution": {"completed": 1, "required": 1}, "workers": ["w-1"],
             "reviews": [], "gates": [], "dependencies": []}]}],
    }
    mission.update(overrides)
    return mission


def _coordination_evidence(**overrides) -> dict:
    coordination = {
        "schema": "rp-coordination-1", "mode": "adaptive hierarchical",
        "observed_at": _iso(T0 - 300),
        "assignments": [{"id": "asg-1", "role": "operational_coordinator",
                         "provider": "provider-a", "model": "model-x",
                         "client": "client-1", "route": "route-1", "state": "active"}],
    }
    coordination.update(overrides)
    return coordination


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """One real project root whose owning record declares both extensions."""
    root = tmp_path / "proj"
    root.mkdir()
    continuation.save(continuation.ContinuationRecord(
        capability="second capability", updated_at=_iso(T0 - 60),
        evidence={"mission": _mission_evidence(),
                  "coordination": _coordination_evidence()},
    ), root / "CONTINUATION.json")
    return root


@pytest.fixture
def registry(tmp_path: Path, project: Path) -> Path:
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(
        {"projects": [{"id": "proj", "name": "Project", "root": str(project)}]}),
        encoding="utf-8")
    return path


@pytest.fixture
def assets(tmp_path: Path) -> Path:
    """The frontend worker's directory, as synthetic files this test owns: the
    fixed allowlist plus the root index. `app.js`/`index.html` may be absent in
    a partial merge — the server must serve what exists and refuse the rest."""
    root = tmp_path / "mission_control"
    root.mkdir()
    for name in ("tokens.css", "fixture.js", "domain.js", "telemetry.js",
                 "components.js", "pages.js", "icon.svg"):
        (root / name).write_text(f"/* synthetic {name} */\n", encoding="utf-8")
    (root / "app.js").write_text("// synthetic app\n", encoding="utf-8")
    (root / "index.html").write_text(
        "<!doctype html><script src=\"/mc/app.js\"></script>\n", encoding="utf-8")
    return root


def _observer(registry: Path, **kwargs) -> mcs.MissionControlObserver:
    clock = {"now": T0}

    def fake_clock() -> float:
        return clock["now"]

    observer = mcs.MissionControlObserver(
        registry, interval=1.0, stale_after=3600.0, clock=fake_clock, **kwargs)
    observer._test_clock = clock  # type: ignore[attr-defined]
    return observer


# --- the fixed route table ----------------------------------------------------------------


def test_the_route_table_is_the_base_three_plus_exactly_the_fixed_allowlist():
    assert mcs.ROUTES[:3] == live_dashboard.ROUTES
    assert set(mcs.ROUTES[3:]) == {f"/mc/{name}" for name in mcs.MC_ASSET_NAMES}
    assert "index.html" not in mcs.MC_ASSET_NAMES  # the root page is not an asset name
    assert len(mcs.ROUTES) == len(set(mcs.ROUTES))


@pytest.mark.parametrize("raw_path, route", [
    ("/", "/"), ("/api/snapshot", "/api/snapshot"), ("/events", "/events"),
    ("/mc/app.js", "/mc/app.js"), ("/mc/tokens.css", "/mc/tokens.css"),
    ("/mc/icon.svg", "/mc/icon.svg"),
    ("/api/snapshot?since=abc", "/api/snapshot"),   # the query never reaches routing
    ("/mc/app.js?v=3", "/mc/app.js"),
])
def test_a_known_route_is_matched_exactly_query_aside(raw_path, route):
    assert mcs.route_request("GET", raw_path) == (route, "")


@pytest.mark.parametrize("raw_path", [
    "/mc/", "/mc", "/mc/index.html", "/mc/../../etc/passwd", "/mc/%2e%2e/x",
    "/mc/%61pp.js", "/mc//app.js", "/mc/app.js/x", "/mc/app.jsx",
    "/mc/missing.js", "/../tools/live_dashboard.py", "/%2e%2e/", "/api",
    "/api/snapshot/", "/events/extra", "/mc/APP.JS", "/mc/app.js%00",
])
def test_no_unknown_path_is_a_route_and_none_of_them_reach_a_filesystem(raw_path):
    assert mcs.route_request("GET", raw_path) == ("", "not-found")


@pytest.mark.parametrize("method", ["POST", "PUT", "HEAD", "DELETE", "OPTIONS", "PATCH"])
def test_every_method_but_get_is_refused(method):
    assert mcs.route_request(method, "/api/snapshot") == ("", "method-not-allowed")


def test_admission_refuses_the_host_before_any_route_is_considered():
    for bad in (None, "", "evil.example", f"evil.example:{PORT}", "127.0.0.1",
                f"127.0.0.1:{PORT + 1}", f"[::1]:{PORT + 1}", "localhost"):
        route, refusal, status = mcs.admitted_route("GET", "/mc/app.js", bad, PORT)
        assert (route, status) == ("", 400)
        assert refusal
    # the DNS-rebinding defence is ordered: a bad Host never reaches the map
    route, refusal, status = mcs.admitted_route("GET", "/definitely/not/a/route",
                                                "evil.example", PORT)
    assert status == 400  # the Host refusal, not the 404


@pytest.mark.parametrize("method, raw_path, status, fragment", [
    ("GET", "/no/such/route", 404, "no such route"),
    ("POST", "/api/snapshot", 405, "GET only"),
    ("GET", "/mc/../x", 404, "no such route"),
])
def test_admission_names_each_refusal(method, raw_path, status, fragment):
    route, refusal, sentence = mcs.admitted_route(method, raw_path, GOOD_HOST, PORT)
    assert route == "" and sentence == status
    assert fragment in refusal


# --- the asset reader: bounded, no-follow, anchored ---------------------------------------


def test_one_allowlisted_asset_is_read_from_the_synth_root(assets):
    body = mcs.read_mc_asset(assets, "app.js")
    assert body == "// synthetic app\n"
    assert mcs.read_mc_asset(assets, "index.html").startswith("<!doctype html>")


def test_a_symlinked_asset_is_a_refusal_never_a_read_of_its_target(tmp_path, assets):
    outside_file = tmp_path / "secret.txt"
    outside_file.write_text("private", encoding="utf-8")
    (assets / "app.js").unlink()
    (assets / "app.js").symlink_to(outside_file)
    with pytest.raises(PreconditionError):
        mcs.read_mc_asset(assets, "app.js")


def test_a_symlinked_component_of_the_name_is_a_refusal(tmp_path, assets):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    target = outside / "app.js"
    target.write_text("moved", encoding="utf-8")
    (assets / "app.js").unlink()
    (assets / "app.js").symlink_to(target)
    with pytest.raises(PreconditionError):
        mcs.read_mc_asset(assets, "app.js")


def test_a_retargeted_assets_root_is_a_refusal_not_a_moved_boundary(tmp_path, assets):
    elsewhere = tmp_path / "other-root"
    elsewhere.mkdir()
    (elsewhere / "app.js").write_text("other", encoding="utf-8")
    (tmp_path / "moved-link").symlink_to(elsewhere)
    with pytest.raises(PreconditionError):
        mcs.read_mc_asset(tmp_path / "moved-link", "app.js")


def test_a_fifo_named_as_an_asset_is_refused_without_blocking(tmp_path, assets):
    (assets / "app.js").unlink()
    try:
        os.mkfifo(assets / "app.js")
    except OSError as exc:  # pragma: no cover - platforms without mkfifo
        if exc.errno != errno.EPERM:
            raise
        pytest.skip("mkfifo is not available here")
    with pytest.raises(PreconditionError):
        mcs.read_mc_asset(assets, "app.js")


def test_a_directory_named_as_an_asset_is_refused(assets):
    (assets / "app.js").unlink()
    (assets / "app.js").mkdir()
    with pytest.raises(PreconditionError):
        mcs.read_mc_asset(assets, "app.js")


def test_an_oversized_asset_is_refused_not_served_truncated(assets):
    (assets / "app.js").write_text("x" * 64, encoding="utf-8")
    with pytest.raises(PreconditionError):
        mcs.read_mc_asset(assets, "app.js", limit=32)
    assert mcs.read_mc_asset(assets, "app.js", limit=64) == "x" * 64


def test_a_missing_asset_is_a_refusal(assets):
    (assets / "app.js").unlink()
    # the base reader's contract: its own refusals are PreconditionError, and
    # an absent leaf is an OSError the HANDLER sentences (503, covered below)
    with pytest.raises(OSError):
        mcs.read_mc_asset(assets, "app.js")


def test_a_non_utf8_asset_is_refused(assets):
    (assets / "app.js").write_bytes(b"\xff\xfe\x00binary")
    with pytest.raises(UnicodeDecodeError):
        mcs.read_mc_asset(assets, "app.js")


# --- the handler: the base surface plus the map, without a socket -------------------------


class _ServerStub:
    def __init__(self, assets_dir, observer=None):
        self.assets_dir = assets_dir
        self.observer = observer
        self.dashboard_port = PORT
        self.html_path = None
        self.sse_slots = threading.BoundedSemaphore(live_dashboard.MAX_SSE_CLIENTS)
        self.stop_event = threading.Event()


def _handler(raw_path: str, *, host: str = GOOD_HOST, method: str = "GET",
             server: _ServerStub = None) -> "mcs.MissionControlHandler":
    """One handler instance with no socket: the request is handed to it the
    way `BaseHTTPRequestHandler` would, and everything it writes lands in a
    buffer this test reads back."""
    handler = mcs.MissionControlHandler.__new__(mcs.MissionControlHandler)
    handler.command = method
    handler.path = raw_path
    handler.request_version = "HTTP/1.1"
    handler.requestline = f"{method} {raw_path} HTTP/1.1"
    handler.client_address = ("127.0.0.1", 54321)
    headers = Message()
    headers["Host"] = host
    handler.headers = headers
    handler.server = server or _ServerStub(Path("/nonexistent-mission-control"))
    handler.wfile = _BytesBuffer()
    handler._headers_buffer = []
    handler.close_connection = True
    return handler


class _BytesBuffer:
    def __init__(self):
        self.data = bytearray()

    def write(self, chunk):
        self.data.extend(chunk)

    def flush(self):
        pass


def _response_of(handler) -> "tuple[int, bytes, bytes]":
    """`(status, header_bytes, body_bytes)` of everything the handler wrote."""
    written = bytes(handler.wfile.data)
    head, separator, body = written.partition(b"\r\n\r\n")
    assert separator
    status = int(head.split(b" ", 2)[1])
    return status, head, body


def test_the_root_serves_the_fixed_index_under_a_tightened_policy(assets):
    handler = _handler("/", server=_ServerStub(assets))
    handler.do_GET()
    status, head, body = _response_of(handler)
    assert status == 200
    assert b"Content-Type: text/html; charset=utf-8" in head
    assert b"Content-Security-Policy" in head
    policy = next(line.split(b":", 1)[1].strip() for line in head.split(b"\r\n")
                  if line.lower().startswith(b"content-security-policy:"))
    directives = {part.split(b" ")[0].decode(): part for part in policy.split(b"; ")}
    assert directives["script-src"] == b"script-src 'self'"  # no inline script at all
    assert b"Access-Control-Allow-Origin" not in head  # no CORS header anywhere
    assert body.startswith(b"<!doctype html>")


def test_one_fixed_asset_is_served_with_its_content_type(assets):
    for name, kind in (("app.js", b"text/javascript"), ("tokens.css", b"text/css"),
                       ("icon.svg", b"image/svg+xml")):
        handler = _handler(f"/mc/{name}", server=_ServerStub(assets))
        handler.do_GET()
        status, head, body = _response_of(handler)
        assert status == 200
        assert kind in head
        assert b"X-Content-Type-Options: nosniff" in head
        assert body == (assets / name).read_bytes()


def test_a_missing_index_is_a_named_refusal_not_an_error(tmp_path):
    empty = tmp_path / "no-assets"
    empty.mkdir()
    handler = _handler("/", server=_ServerStub(empty))
    handler.do_GET()
    status, _, body = _response_of(handler)
    assert status == 503
    assert b"index.html" in body


def test_the_handler_refuses_the_host_first_and_unknown_paths(assets):
    server = _ServerStub(assets)
    for raw_path, host, status in (
            ("/mc/app.js", "evil.example", 400),
            ("/", None, 400),
            ("/mc/%2e%2e/app.js", GOOD_HOST, 404),
            ("/mc/../tools/live_dashboard.py", GOOD_HOST, 404),
            ("/mc/absent.js", GOOD_HOST, 404),
            ("/", GOOD_HOST, 200)):
        handler = _handler(raw_path, host=host, server=server)
        handler.do_GET()
        assert _response_of(handler)[0] == status, raw_path


def test_a_symlinked_asset_is_refused_by_the_handler_not_served(tmp_path, assets):
    outside_file = tmp_path / "secret.js"
    outside_file.write_text("stolen", encoding="utf-8")
    (assets / "app.js").unlink()
    (assets / "app.js").symlink_to(outside_file)
    handler = _handler("/mc/app.js", server=_ServerStub(assets))
    handler.do_GET()
    status, _, body = _response_of(handler)
    assert status == 503
    assert b"stolen" not in body


def test_the_snapshot_route_serves_the_extended_snapshot(registry, assets):
    observer = _observer(registry)
    handler = _handler("/api/snapshot", server=_ServerStub(assets, observer))
    handler.do_GET()
    status, head, body = _response_of(handler)
    assert status == 200
    assert b"Content-Type: application/json" in head
    snapshot = json.loads(body)
    assert snapshot["schema"] == "rp-live-dashboard-1"
    (project,) = snapshot["projects"]
    assert project["mission"]["availability"] == "AVAILABLE"
    assert project["git"]["availability"] == "UNAVAILABLE"


def test_the_server_rejects_ports_it_cannot_bind_safely():
    for bad in (0, -1, 65536, "8788", None):
        with pytest.raises(PreconditionError):
            mcs.make_server(_observer(Path("/nonexistent-registry")), port=bad)


# --- the observer: the base loop with three additive fields ------------------------------


def test_the_extended_snapshot_keeps_every_base_field(registry):
    observer = _observer(registry)
    snapshot = observer.snapshot()
    assert snapshot["schema"] == live_dashboard.SCHEMA
    base = live_dashboard.build_snapshot(registry, stale_after=3600.0, now=T0)
    (project, base_project) = snapshot["projects"][0], base["projects"][0]
    for field in ("id", "name", "tier", "state", "state_reason", "capability",
                  "next_action", "source_updated_at", "freshness", "progress", "eta",
                  "work", "workers", "blockers", "tasks", "events", "verification",
                  "resources", "warnings"):
        assert project[field] == base_project[field], field
    assert project["state"] == base_project["state"]  # the owner still derives state


def test_the_extension_readings_come_from_the_cached_owning_evidence(registry):
    snapshot = _observer(registry).snapshot()
    (project,) = snapshot["projects"]
    mission = project["mission"]
    assert mission["availability"] == "AVAILABLE"
    assert mission["schema"] == "rp-mission-1"
    assert mission["observed_tasks"] == 1 == mission["declared_tasks"]
    assert mission["accepted_tasks"] == 1 and mission["acceptance_measured"] is True
    assert mission["provenance"] == "continuation.evidence.mission"
    coordination = project["coordination"]
    assert coordination["availability"] == "AVAILABLE"
    assert coordination["counts"]["operational_coordinator"] == 1
    assert coordination["provenance"] == "continuation.evidence.coordination"
    assert project["git"] == mcg.unavailable_reading(project["git"]["reason"])


def test_an_owner_refused_record_yields_unavailable_extensions_not_refusals(tmp_path):
    root = tmp_path / "broken"
    root.mkdir()
    (root / "CONTINUATION.json").write_text("{ not json", encoding="utf-8")
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"projects": [{"id": "broken", "root": str(root)}]}),
                        encoding="utf-8")
    snapshot = _observer(registry).snapshot()
    (project,) = snapshot["projects"]
    assert project["state"] == "UNKNOWN"
    assert project["mission"]["availability"] == "UNAVAILABLE"
    assert project["coordination"]["availability"] == "UNAVAILABLE"
    assert project["git"]["availability"] == "UNAVAILABLE"


def test_the_revision_is_a_content_signature_over_the_extended_snapshot(registry, project):
    observer = _observer(registry)
    first = observer.snapshot()
    # only the observation clock moves: same content, same revision
    observer._test_clock["now"] = T0 + 10
    observer.refresh()
    assert observer.snapshot()["revision"] == first["revision"]
    # the extension's own content mints a new revision
    continuation.save(continuation.ContinuationRecord(
        capability="second capability", updated_at=_iso(T0 - 60),
        evidence={"mission": _mission_evidence(declared_tasks=2),
                  "coordination": _coordination_evidence()},
    ), project / "CONTINUATION.json")
    observer.refresh()
    changed = observer.snapshot()
    assert changed["revision"] != first["revision"]
    assert changed["projects"][0]["mission"]["availability"] == "PARTIAL"
    # a freshness VERDICT crossing its horizon is content, not clock noise
    aged_observer = mcs.MissionControlObserver(
        registry, interval=1.0, stale_after=1.0, clock=lambda: T0 + 600)
    aged = aged_observer.snapshot()
    assert aged["revision"] not in (first["revision"], changed["revision"])
    assert aged["projects"][0]["mission"]["freshness"] == "STALE"


def test_the_sse_frame_is_the_base_frame_over_the_extended_snapshot(registry):
    observer = _observer(registry)
    snapshot = observer.snapshot()
    frame = live_dashboard.sse_frame(snapshot)
    assert frame.startswith("event: snapshot\n")
    assert f"id: {snapshot['revision']}\n" in frame
    payload = json.loads(frame.split("data: ", 1)[1].splitlines()[0])
    assert payload["projects"][0]["mission"]["availability"] == "AVAILABLE"
    # the id line is a CONTENT id: recomputing the digest over the parsed
    # payload, with the module's own clock-field stripping, reproduces it
    assert live_dashboard.revision_of(mcs._strip_extension_ages(payload)) == \
        snapshot["revision"]


def test_wait_for_change_wakes_on_extension_content_only(registry, project):
    observer = _observer(registry)
    first = observer.snapshot()
    seen = {"woken": None}

    def waiter():
        seen["woken"] = observer.wait_for_change(first["revision"], timeout=5.0)

    thread = threading.Thread(target=waiter)
    thread.start()
    observer._test_clock["now"] = T0 + 5  # clock-only movement never wakes anyone
    observer.refresh()
    continuation.save(continuation.ContinuationRecord(
        capability="second capability", updated_at=_iso(T0 - 60),
        evidence={"mission": _mission_evidence(),
                  "coordination": _coordination_evidence(assignments=[])}),
        project / "CONTINUATION.json")
    observer.refresh()
    thread.join(timeout=6.0)
    assert seen["woken"] is not None and seen["woken"] != first["revision"]


def test_an_observatory_is_consulted_on_the_observer_clock_never_per_request(registry):
    calls = {"runner": 0}

    def counting_runner(path, arguments, timeout=None):
        calls["runner"] += 1
        # the recorded shape of a resolvable HEAD; the rest never runs
        if arguments[:3] == ("rev-parse", "--verify", "--quiet"):
            return (0, "f" * 40 + "\n")
        if arguments[:1] == ("log",):
            return (0, "")
        return (0, "")

    repository = mcg.GitRepository(project_id="proj", alias="Project",
                                   path="/synthetic/repo", ref="HEAD")
    observatory = mcg.GitObservatory({"proj": repository}, runner=counting_runner,
                                     clock=lambda: T0)
    observer = _observer(registry, git_observatory=observatory)
    first = observer.snapshot()
    assert calls["runner"] > 0  # the observer's publish asked once
    after_first = calls["runner"]
    observer._test_clock["now"] = T0 + 10
    observer.refresh()
    observer.snapshot()
    assert calls["runner"] == after_first  # inside the floor: no git for a publish
    assert first["projects"][0]["git"]["scope"] == "Project"


def test_git_config_warnings_reach_the_snapshot(registry):
    observer = _observer(registry, git_config_warnings=("one synthetic note",))
    snapshot = observer.snapshot()
    assert "one synthetic note" in snapshot["warnings"]


def test_a_degraded_registry_keeps_labelled_rows_with_their_extensions(registry):
    observer = _observer(registry)
    observer.snapshot()
    registry.unlink()  # the source goes away under a running observer
    observer.refresh()
    degraded = observer.snapshot()
    (project,) = degraded["projects"]
    assert "registry could not be read" in degraded["warnings"][0]
    assert project["mission"]["availability"] == "AVAILABLE"  # labelled, not dropped
    assert any("last known reading" in warning for warning in project["warnings"])


# --- the command line: read-only entries --------------------------------------------------


def test_once_prints_one_extended_snapshot_and_makes_no_server(registry, capsys, monkeypatch):
    monkeypatch.chdir(registry.parent)
    served = []

    def never_serve(**kwargs):
        served.append(kwargs)

    monkeypatch.setattr(mcs, "serve", never_serve)
    code = mcs._cli(["--registry", str(registry), "--once"])
    assert code == 0 and served == []
    printed = json.loads(capsys.readouterr().out)
    (project,) = printed["projects"]
    assert project["mission"]["availability"] == "AVAILABLE"
    assert project["git"]["availability"] == "UNAVAILABLE"


def test_the_cli_refuses_a_missing_registry_and_a_missing_git_config(
        tmp_path, monkeypatch, capsys):
    """Every refusal arrives before a server, a snapshot or any record write.

    The argv is strings throughout, exactly as a shell hands the real CLI to
    argparse (``--port 99999`` reaches the parser as ``"99999"``, parses as an
    integer, and is then refused for being outside the loopback range) — the
    harness used to pass a Python ``int`` in argv, which argparse can never
    receive from a real invocation."""
    served = []

    def never_serve(**kwargs):
        served.append(kwargs)

    monkeypatch.setattr(mcs, "serve", never_serve)
    with pytest.raises(PreconditionError):
        mcs._cli(["--registry", str(tmp_path / "absent.json"), "--once"])
    registry = tmp_path / "r.json"
    registry.write_text(json.dumps({"projects": []}), encoding="utf-8")
    before = registry.read_bytes()
    refusals = (
        ["--registry", str(registry),
         "--git-config", str(tmp_path / "absent-git.json"), "--once"],
        ["--registry", str(registry), "--port", "99999", "--once"],
        ["--registry", str(registry), "--interval", "0", "--once"],
    )
    for argv in refusals:
        with pytest.raises(PreconditionError):
            mcs._cli(argv)
    with pytest.raises(SystemExit):  # argparse sentences a non-integer port itself
        mcs._cli(["--registry", str(registry), "--port", "not-a-port", "--once"])
    # a refusal never starts a server, prints a snapshot, or touches the records
    assert served == []
    assert capsys.readouterr().out == ""
    assert registry.read_bytes() == before


def test_help_names_every_safe_entry():
    import contextlib
    import io
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), pytest.raises(SystemExit) as caught:
        mcs._cli(["--help"])
    assert caught.value.code == 0
    text = buffer.getvalue()
    for flag in ("--registry", "--port", "--git-config", "--once", "--assets-dir"):
        assert flag in text
