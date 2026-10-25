"""Optional read-only Git observability for Mission Control — explicit config only.

This module answers ONE bounded question per explicitly configured repository
— *what does this local repository's own history say, and how fresh is that
reading* — and refuses everything the frozen contract refuses:

*   **No discovery, no network, no writes, and NO executor of its own.** A
    repository enters this module only through an explicit `--git-config` file
    that names the project id, a display alias, an authorized repository path
    and an explicit ref. Nothing scans for repositories, walks remotes, reads
    org or profile calendars, or guesses a GitHub URL. The git invocations are
    plumbing only (`rev-parse`, `log`, `rev-list`, `merge-base`) — and every one
    of them runs through the pack's OWNING local read boundary,
    `gitread.probe`: the constructed no-child git directory (`sterile`), the
    read-only verb allowlist, the macOS child-process denial and the Trace2
    check that no program was started. Disabling fsmonitor and gc around a
    plain `subprocess.Popen` with inherited configuration proves nothing — a
    configured signature helper (`log.showSignature` + `gpg.program`) can start
    from `git log` regardless — so this module spawns NO process itself and
    fails closed to `UNAVAILABLE` whenever the owning boundary is unavailable
    or refuses. Optional Git observability stays explicitly unavailable rather
    than run one command outside that barrier. No fetch, no push, no status, no
    hooks, no remote traffic of any kind.
*   **A remote is only an explicitly configured, same-lineage, CACHED ref.**
    `refs/remotes/...` (a ref that already exists locally because somebody
    fetched it) with `"lineage": "same"` declared in the config; the lineage
    is then VERIFIED with `merge-base` before any comparison is answered. A
    comparable remote carries its OWN daily counts, total, last-commit
    timestamp and window — a head alone is not a remote reading — and a
    configured remote that cannot be established is an explicit independent
    `UNAVAILABLE` object with those figures null, never a zero heatmap, never
    a zero ahead/behind. An unrelated history, a missing cached ref or a
    guessed URL is refused the same way. There is no private/public
    rewritten-history comparison in this phase: no approved mapping exists,
    so none is attempted.
*   **Ahead/behind come from comparable rev-list object sets** —
    `git rev-list --left-right --count LOCAL...REMOTE` counts the objects
    reachable from exactly one side. Totals are never subtracted from each
    other, because two totals over overlapping histories are not a divergence
    measure.
*   **Daily counts use the COMMITTED-AT instant in UTC** (`%cI`, the
    committer date), bucketed over an annual rolling window (365 UTC days
    ending at the observation date, derived from the OBSERVATION clock and
    never from a hardcoded reference year), over the unique commits reachable
    from the configured ref — `git log` walks each commit once, merges
    included — and `total` is the sum of the daily counts, so the two always
    reconcile. Each history carries its own window start and end so a day
    with no row reads as "no commits that day", not "outside the calendar".
*   **Public-safe display only.** The projected reading carries the display
    alias as its scope. No filesystem root, no remote URL, no machine path, no
    credential and no private-to-public mapping is emitted anywhere in it.
*   **Bounded snapshots, refreshed on the observer's clock.** One cached
    reading per configured repository, refreshed at a floor of sixty seconds
    — never per browser or SSE request — and re-AGED at read time from the
    reading's own `observed_at`, the same rule the base snapshot holds.

The runner is injectable: every git fact in this module flows through
`runner(path, arguments) -> (returncode, stdout_text)`, so the tests exercise
recorded synthetic output and no git binary is ever executed by them. The
DEFAULT runner adds no executor at all — it forwards to `gitread.probe`, the
pack's owning local read boundary, and translates every refusal into a
`GitRefused` the observation reads as `UNAVAILABLE`. The native installed git
is the coordinator's to run, only through that barrier.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import gitread
from errors import PreconditionError

__all__ = [
    "GIT_CONFIG_SCHEMA",
    "MAX_CONFIG_BYTES",
    "MAX_REPOSITORIES",
    "MAX_COMMIT_LINES",
    "GIT_REFRESH_FLOOR_SECONDS",
    "GIT_FRESHNESS_SECONDS",
    "GIT_TIMEOUT_SECONDS",
    "GIT_PROVENANCE",
    "GitRepository",
    "GitRefused",
    "load_git_config",
    "unavailable_reading",
    "daily_window",
    "bucket_daily",
    "GitObservatory",
]

#: The one config schema this module reads. Anything else is a refusal, not a
#: best-effort parse of a document this reader was never given.
GIT_CONFIG_SCHEMA = "rp-mission-control-git-1"

#: Bounds. A config past its byte bound is refused before it is parsed; a
#: repository list past its entry bound is truncated with a warning; a git
#: output past its byte or line bound is a refusal, not a truncation, because
#: a truncated history is not a reading about the history.
MAX_CONFIG_BYTES = 64 * 1024
MAX_REPOSITORIES = 16
MAX_GIT_OUTPUT_BYTES = 1024 * 1024
MAX_COMMIT_LINES = 20000

#: The refresh floor: cached Git snapshots are refreshed at most this often
#: (and at LEAST this often while the observer keeps ticking). Serving a
#: browser or SSE request never triggers a git invocation.
GIT_REFRESH_FLOOR_SECONDS = 60.0

#: How old a cached Git reading may be before its freshness verdict reads
#: STALE. Re-derived at read time from the reading's own `observed_at`.
GIT_FRESHNESS_SECONDS = 300.0

#: The subprocess timeout for one git invocation.
GIT_TIMEOUT_SECONDS = 10.0

GIT_PROVENANCE = "explicit --git-config repository observation (read-only, no network)"

#: Every text field this module re-emits is clipped, because the browser
#: renders it and a value of unbounded length is not a reading.
MAX_TEXT = 200

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

_SAFE_BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")


class GitRefused(Exception):
    """One git invocation that cannot be answered: a timeout, a missing
    binary, output past the bound, or a non-zero exit from a command whose
    success was required. A refusal, never a pass."""


def _clip(text: object, limit: int = MAX_TEXT) -> str:
    single = " ".join(str(text).split())
    return single if len(single) <= limit else single[: limit - 1] + "…"


def _text(value: object, limit: int = MAX_TEXT) -> "str | None":
    if isinstance(value, str) and value.strip():
        return _clip(value, limit)
    return None


@dataclass(frozen=True)
class GitRepository:
    """One explicitly authorized repository, exactly as the config named it.

    `alias` is the only identity the projected reading ever carries: `path`,
    `ref` and `remote_ref` are authorization facts for the reader, not display
    fields, and none of them is re-emitted."""

    project_id: str
    alias: str
    path: str
    ref: str
    remote_ref: "str | None" = None
    classification: str = "private"

    def as_scope(self) -> str:
        return self.alias


def unavailable_reading(reason: str) -> dict:
    """The Git reading that establishes nothing. Every figure is `None` — not
    zero, not an empty heatmap pretending to be a measured one — and the
    reason names what was not established."""
    return {
        "availability": "UNAVAILABLE",
        "reason": _clip(reason),
        "observed_at": None,
        "freshness": "UNKNOWN",
        "age_seconds": None,
        "scope": None,
        "classification": "private",
        "provenance": GIT_PROVENANCE,
        "local": None,
        "remote": None,
        "comparable": None,
        "ahead": None,
        "behind": None,
    }


# --- the config ------------------------------------------------------------------------


def load_git_config(path: "str | os.PathLike", *,
                    max_bytes: int = MAX_CONFIG_BYTES
                    ) -> "tuple[dict[str, GitRepository], list[str]]":
    """Read the explicit allowlist config: `(repositories by project_id,
    warnings)`. The file is data, never authority — every entry is validated,
    an invalid entry is skipped with a warning, and an unreadable or
    shapeless config is a refusal (an empty dashboard would be asserting "no
    repositories", which is not what a broken config says).

    Shape::

        {"schema": "rp-mission-control-git-1",
         "repositories": [
           {"project_id": "p1", "alias": "Demo project", "path": "/abs/repo",
            "ref": "refs/heads/main",
            "remote": {"ref": "refs/remotes/origin/main", "lineage": "same"},
            "classification": "DEMO"}]}

    `ref` may be `HEAD` or a `refs/...` name. A `remote` entry must name a
    CACHED ref (`refs/remotes/...`) and declare `"lineage": "same"` — anything
    else is skipped with a warning, because a remote this config cannot vouch
    for is not a safe comparison, and this phase has no approved
    private/public mapping to vouch with."""
    target = os.fspath(path)
    try:
        descriptor = os.open(target, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except OSError as exc:
        raise PreconditionError("the git config cannot be read",
                                path=target, error=type(exc).__name__) from exc
    try:
        mode = os.fstat(descriptor).st_mode
        if not stat_S_ISREG(mode):
            raise PreconditionError("the git config is not a regular file, so it cannot "
                                    "be read bounded", path=target)
        chunks: list[bytes] = []
        total = 0
        while total <= max_bytes:
            chunk = os.read(descriptor, max_bytes + 1 - total)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
    finally:
        os.close(descriptor)
    raw = b"".join(chunks)
    if len(raw) > max_bytes:
        raise PreconditionError("the git config is larger than this reader will hold",
                                path=target, limit=max_bytes, size_at_least=len(raw))
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PreconditionError("the git config is not UTF-8 text", path=target) from exc
    try:
        document = json.loads(text)
    except ValueError as exc:
        raise PreconditionError("the git config is not readable JSON", path=target,
                                error=str(exc)[:120]) from exc
    if not isinstance(document, dict) or document.get("schema") != GIT_CONFIG_SCHEMA:
        raise PreconditionError(
            f"the git config does not declare schema {GIT_CONFIG_SCHEMA!r}", path=target)
    rows = document.get("repositories")
    if not isinstance(rows, list):
        raise PreconditionError("the git config declares a repositories list", path=target)

    repositories: dict[str, GitRepository] = {}
    warnings: list[str] = []
    for position, row in enumerate(rows[:MAX_REPOSITORIES]):
        where = f"git config repository {position + 1}"
        if not isinstance(row, dict):
            warnings.append(f"{where} is not an object and was skipped")
            continue
        project_id = row.get("project_id")
        if not (isinstance(project_id, str) and _ID.fullmatch(project_id)):
            warnings.append(f"{where} declares no short stable project_id and was skipped")
            continue
        if project_id in repositories:
            warnings.append(f"{where} repeats project_id {project_id!r}; the first entry "
                            f"stands and nothing the later one says overwrites it")
            continue
        alias = _text(row.get("alias"), 80)
        if alias is None:
            warnings.append(f"{where} ({project_id}) declares no alias and was skipped")
            continue
        repository_path = row.get("path")
        if not isinstance(repository_path, str) or not repository_path.strip():
            warnings.append(f"{where} ({project_id}) declares no path and was skipped")
            continue
        repository_path = repository_path.strip()
        if not os.path.isabs(repository_path) or ".." in repository_path.split(os.sep):
            warnings.append(f"{where} ({project_id}) must name an absolute authorized "
                            f"path; it does not, and was skipped")
            continue
        ref = row.get("ref", "HEAD")
        if not (isinstance(ref, str) and (ref == "HEAD" or ref.startswith("refs/"))
                and _SAFE_BRANCH.fullmatch(ref)):
            warnings.append(f"{where} ({project_id}) declares ref {_clip(ref, 60)!r}, "
                            f"which is not HEAD or a refs/ name; skipped")
            continue
        remote = row.get("remote")
        remote_ref: "str | None" = None
        if remote is not None:
            ok = (isinstance(remote, dict)
                  and isinstance(remote.get("ref"), str)
                  and remote.get("ref").startswith("refs/remotes/")
                  and _SAFE_BRANCH.fullmatch(remote["ref"])
                  and remote.get("lineage") == "same")
            if not ok:
                warnings.append(
                    f"{where} ({project_id}) declares a remote that is not an explicit "
                    f"cached refs/remotes/ ref with lineage 'same'; no remote comparison "
                    f"is made for it")
            else:
                remote_ref = remote["ref"]
        classification = row.get("classification", "private")
        if classification not in ("DEMO", "private"):
            classification = "private"
        repositories[project_id] = GitRepository(
            project_id=project_id, alias=alias, path=repository_path, ref=ref,
            remote_ref=remote_ref, classification=classification)
    if len(rows) > MAX_REPOSITORIES:
        warnings.append(f"the git config declares {len(rows)} repositories; only the first "
                        f"{MAX_REPOSITORIES} are read")
    return repositories, warnings


def stat_S_ISREG(mode: int) -> bool:
    """`stat.S_ISREG` without importing `stat` at module top — kept as a tiny
    named helper so the regular-file refusal reads as a rule, not an idiom."""
    import stat

    return stat.S_ISREG(mode)


# --- pure history helpers ---------------------------------------------------------------


def daily_window(now_epoch: float) -> "tuple[datetime.date, datetime.date]":
    """The annual rolling window as `(first_date, last_date)` in UTC: 365 days
    ending at the observation date. The window is decided by the OBSERVATION
    clock, never by the newest commit, so a repository with no commits at all
    still has a well-defined empty window — which the reading only reaches
    when the history was genuinely observed."""
    end = datetime.fromtimestamp(now_epoch, tz=timezone.utc).date()
    return end - timedelta(days=364), end


def bucket_daily(commit_moments: "list[str]", *, now_epoch: float) -> "tuple[list[dict], int]":
    """Committed-at instants (`%cI` lines) as `(daily rows, total)`.

    Each instant is parsed STRICTLY (it is git's own strict ISO output; a line
    that will not parse is a corrupt observation and raises `GitRefused`
    rather than being quietly dropped or bucketed at midnight), converted to
    UTC, and counted only inside the annual rolling window. `total` is the sum
    of the rows, so the two reconcile by construction."""
    first_date, last_date = daily_window(now_epoch)
    counts: dict = {}
    for line in commit_moments[:MAX_COMMIT_LINES]:
        stamp = line.strip()
        if not stamp:
            continue
        try:
            moment = datetime.fromisoformat(stamp)
        except ValueError as exc:
            raise GitRefused(
                f"a committed-at instant git reported ({_clip(stamp, 40)!r}) is not a "
                f"parseable timestamp") from exc
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        day = moment.astimezone(timezone.utc).date()
        if first_date <= day <= last_date:
            counts[day] = counts.get(day, 0) + 1
    daily = [{"date": day.isoformat(), "count": counts[day]}
             for day in sorted(counts)]
    return daily, sum(row["count"] for row in daily)


def _window_reading(now_epoch: float) -> dict:
    """The window every daily reading of this observation was bucketed into —
    `{"first", "last", "days"}` in UTC, derived from the OBSERVATION clock.
    The reading carries it so a day with no row reads as "no commits that
    day" rather than "outside the calendar", and so no consumer has to
    reconstruct — or hardcode — a reference year."""
    first_date, last_date = daily_window(now_epoch)
    return {"first": first_date.isoformat(), "last": last_date.isoformat(),
            "days": (last_date - first_date).days + 1}


def _parse_log(log_text: str) -> "tuple[list[str], dict | None]":
    """`git log --format=%H%x1f%cI%x1f%s` output as `(committed-at instants,
    newest-commit row)`. The newest commit is the FIRST line; every instant is
    validated later by `bucket_daily`, which refuses a line that will not
    parse rather than bucketing it at midnight."""
    moments: list[str] = []
    last_commit = None
    for line in log_text.splitlines():
        if not line.strip():
            continue
        sha, _, rest = line.partition("\x1f")
        committed, _, summary = rest.partition("\x1f")
        moments.append(committed)
        if last_commit is None:
            last_commit = {"sha": sha, "committed_at": committed,
                           "summary": _clip(summary, 120)}
    return moments, last_commit


# --- the default runner: the pack's owning boundary, or nothing ------------------------


def _default_runner(path: str, arguments: "tuple[str, ...]", *,
                    timeout: float = GIT_TIMEOUT_SECONDS,
                    max_bytes: int = MAX_GIT_OUTPUT_BYTES) -> "tuple[int, str]":
    """One read-only git plumbing question, through `gitread.probe` — the
    pack's OWNING local read boundary — or a refusal.

    This module does not launch git. The owning boundary constructs a fresh
    git directory whose configuration the subject repository does not control
    (`sterile`), denies child programs with the macOS no-child barrier and
    checks Git's own Trace2 record that none was started, and admits only its
    read-only verb allowlist. That is the ONLY guarantee that answers the
    frozen security requirement: a `git log` under inherited configuration can
    execute a configured signature helper (`log.showSignature` together with
    `gpg.program`) even with fsmonitor and gc disabled, so "helpers were
    disabled" is not evidence and a second, weaker executor is not added.

    Fail closed, always: a verb outside the allowlist, a host where the
    no-child barrier is unavailable (non-macOS), a timeout, a refused
    invocation or output past this reader's bound each raise `GitRefused`,
    which the observation collapses to an `UNAVAILABLE` reading. Optional Git
    observability stays explicitly unavailable rather than run one command
    outside the barrier. The refusal sentence carries the boundary's generic
    cause only — never its stderr detail, which can quote repository paths."""
    if not (isinstance(timeout, (int, float)) and math.isfinite(timeout) and timeout > 0):
        raise GitRefused("the git timeout must be a positive finite number of seconds")
    verb = str(arguments[0]) if arguments else ""
    if verb not in gitread.READ_ONLY_VERBS:
        raise GitRefused(f"git {verb!r} is not one of the owning boundary's read-only "
                          "verbs, so this module will not run it")
    try:
        answer = gitread.probe(path, *(str(argument) for argument in arguments),
                               timeout=timeout)
    except gitread.GitRefusal as exc:
        raise GitRefused(f"the owning git read boundary refused the invocation "
                          f"({_clip(exc.cause, 90)})") from exc
    except Exception as exc:  # IntegrityError and anything unexpected: refuse, never guess
        raise GitRefused(f"the owning git read boundary could not be used "
                          f"({type(exc).__name__})") from exc
    if not answer.answered:
        cause = _clip(answer.cause, 90) or "unavailable on this host"
        raise GitRefused(f"git could not be asked through the no-child boundary ({cause})")
    if len(answer.value) > max_bytes:
        raise GitRefused("git produced more output than this reader will hold")
    status = answer.status if answer.status is not None else (0 if answer.ok else 1)
    return status, answer.value


# --- one repository's observation ------------------------------------------------------


def _observe_repository(repository: GitRepository, *, runner, now_epoch: float,
                        timeout: float) -> dict:
    """One repository's reading, from the repository's own local objects.

    Every fact comes from a plumbing invocation through the injected runner;
    any refusal collapses to an `UNAVAILABLE` reading naming the reason —
    never a partial object with zeros where figures should be."""
    try:
        code, head_text = _invoke(runner, repository.path,
                                  ("rev-parse", "--verify", "--quiet",
                                   repository.ref + "^{commit}"), timeout=timeout)
    except GitRefused as exc:
        return unavailable_reading(f"the repository's {repository.ref} could not be "
                                   f"resolved: {exc}")
    if code != 0 or not head_text.strip():
        return unavailable_reading(
            f"the repository's {repository.ref} could not be resolved, so no local git "
            f"reading exists")
    head = head_text.strip().splitlines()[0].strip()
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        return unavailable_reading("the resolved object is not a commit id this reader "
                                   "will re-emit")

    branch: "str | None" = None
    if repository.ref == "HEAD":
        # `symbolic-ref` is NOT one of the owning boundary's read-only verbs,
        # so the branch question is asked in a form that boundary admits:
        # `rev-parse --symbolic-full-name HEAD` answers `refs/heads/<name>`
        # when HEAD sits on a branch and something else (or nothing) when it
        # does not — and only a `refs/heads/` answer is claimed as a branch,
        # so a detached HEAD reports NO branch rather than a wrong one.
        try:
            code, name_text = _invoke(runner, repository.path,
                                      ("rev-parse", "--symbolic-full-name", "HEAD"),
                                      timeout=timeout)
        except GitRefused as exc:
            return unavailable_reading(f"the branch could not be read: {exc}")
        if code == 0:
            for line in name_text.splitlines():
                candidate = line.strip()
                if candidate.startswith("refs/heads/"):
                    candidate = candidate[len("refs/heads/"):]
                    branch = candidate if _SAFE_BRANCH.fullmatch(candidate) else None
                break  # the first line is HEAD's own answer; the rest is not consulted
    else:
        branch = (repository.ref[len("refs/heads/"):] if repository.ref.startswith(
            "refs/heads/") else repository.ref)

    try:
        code, log_text = _invoke(runner, repository.path,
                                 ("log", "--no-decorate", "--format=%H%x1f%cI%x1f%s",
                                  repository.ref), timeout=timeout)
    except GitRefused as exc:
        return unavailable_reading(f"the commit history could not be read: {exc}")
    if code != 0:
        return unavailable_reading("the commit history could not be read, so no local git "
                                   "reading exists")
    commit_moments, last_commit = _parse_log(log_text)
    if len(commit_moments) > MAX_COMMIT_LINES:
        return unavailable_reading(
            f"the history exposes more than {MAX_COMMIT_LINES} commits, past this "
            f"reader's bound")
    try:
        daily, total = bucket_daily(commit_moments, now_epoch=now_epoch)
    except GitRefused as exc:
        return unavailable_reading(str(exc))
    window = _window_reading(now_epoch)

    remote = None
    comparable = False
    ahead: "int | None" = None
    behind: "int | None" = None
    reason: "str | None" = None
    if repository.remote_ref is not None:
        # A remote is comparable only when it is an EXPLICIT CACHED ref that
        # resolves offline AND shares a lineage with the local ref. Anything
        # else — missing locally, unrelated history, unreadable counts —
        # leaves every remote figure null with the reason named, never zero:
        # the remote is its own UNAVAILABLE object so the UI can say "remote
        # unknown" independently of a healthy local reading. No private/public
        # mapping exists in this phase, so no rewritten-history comparison is
        # ever attempted.
        remote_sha = ""
        remote_lineage = None
        remote_history = None
        try:
            remote_code, remote_text = _invoke(
                runner, repository.path,
                ("rev-parse", "--verify", "--quiet", repository.remote_ref + "^{commit}"),
                timeout=timeout)
            if remote_code == 0 and remote_text.strip():
                candidate = remote_text.strip().splitlines()[0].strip()
                remote_sha = candidate if re.fullmatch(r"[0-9a-f]{40}", candidate) else ""
                if not remote_sha:
                    reason = ("the configured cached remote ref resolves to something "
                              "that is not a commit id")
            else:
                reason = ("the configured cached remote ref is not present locally, so no "
                          "remote comparison is made — a guessed URL is not a safe remote")
        except GitRefused as exc:
            reason = f"the configured cached remote ref could not be resolved: {exc}"
        if remote_sha and reason is None:
            try:
                base_code, _ = _invoke(runner, repository.path,
                                       ("merge-base", head, remote_sha), timeout=timeout)
                if base_code != 0:
                    reason = ("the configured cached remote ref shares no lineage with the "
                              "local ref, so the two histories are not comparable and no "
                              "rewritten-history mapping exists in this phase")
                else:
                    remote_lineage = "same"
                    count_code, counts_text = _invoke(
                        runner, repository.path,
                        ("rev-list", "--left-right", "--count", f"{head}...{remote_sha}"),
                        timeout=timeout)
                    fields = counts_text.strip().split()
                    if count_code == 0 and len(fields) == 2 and all(
                            value.isdigit() for value in fields):
                        # Object sets, not totals: ahead is the count of
                        # objects reachable from the local ref and not the
                        # remote's, behind the mirror image. Subtraction of
                        # two population totals is never a divergence measure.
                        ahead, behind = int(fields[0]), int(fields[1])
                        comparable = True
                    else:
                        reason = "the rev-list object-set counts could not be read"
            except GitRefused as exc:
                reason = f"the comparison could not be computed: {exc}"
        if comparable:
            # The comparable remote carries its OWN history reading — daily
            # counts, total, last commit and window — read from the cached ref
            # exactly as the local one was, because a head alone is not a
            # remote reading and a remote calendar is not this local calendar.
            try:
                remote_code, remote_log = _invoke(
                    runner, repository.path,
                    ("log", "--no-decorate", "--format=%H%x1f%cI%x1f%s",
                     repository.remote_ref), timeout=timeout)
            except GitRefused as exc:
                remote_code, remote_log = 1, str(exc)
            if remote_code == 0:
                remote_moments, remote_last = _parse_log(remote_log)
                try:
                    remote_daily, remote_total = bucket_daily(
                        remote_moments, now_epoch=now_epoch)
                    remote_history = {
                        "daily": remote_daily, "total": remote_total,
                        "last_commit": remote_last, "window": window}
                except GitRefused as exc:
                    reason = f"the cached remote history could not be read: {exc}"
            else:
                reason = "the cached remote history could not be read, so its daily reading is not established"
        if remote_history is not None:
            remote = {"availability": "AVAILABLE", "reason": None,
                      "head": remote_sha, "lineage": remote_lineage,
                      "observed_at": None, **remote_history}
        else:
            # Explicit independent unavailable fields: the figures are null —
            # not zero — and the reason names what was not established.
            remote = {"availability": "UNAVAILABLE", "reason": _clip(reason or "no remote reading is established"),
                      "head": remote_sha or None, "lineage": remote_lineage,
                      "observed_at": None, "daily": None, "total": None,
                      "last_commit": None, "window": None}

    observed_at = datetime.fromtimestamp(now_epoch, tz=timezone.utc).isoformat(
        timespec="seconds")
    if remote is not None and remote["observed_at"] is None:
        remote["observed_at"] = observed_at
    return {
        "availability": "AVAILABLE",
        "reason": reason,
        "observed_at": observed_at,
        "freshness": "FRESH",
        "age_seconds": 0,
        "scope": repository.as_scope(),
        "classification": repository.classification,
        "provenance": GIT_PROVENANCE,
        "local": {
            "daily": daily,
            "total": total,
            "last_commit": last_commit,
            "branch": branch,
            "head": head,
            "window": window,
        },
        "remote": remote,
        "comparable": comparable,
        "ahead": ahead,
        "behind": behind,
    }


def _takes_timeout(runner) -> bool:
    """Whether an injected runner accepts the `timeout` keyword — the default
    runner does; a recorded fixture may not. Injected runners are how the
    tests exercise this module without executing git."""
    import inspect

    try:
        parameters = inspect.signature(runner).parameters
    except (TypeError, ValueError):
        return False
    return "timeout" in parameters or any(p.kind is inspect.Parameter.VAR_KEYWORD
                                          for p in parameters.values())


def _invoke(runner, path: str, arguments: "tuple[str, ...]", *,
            timeout: float) -> "tuple[int, str]":
    """One runner call, normalising the optional-timeout seam."""
    if _takes_timeout(runner):
        return runner(path, arguments, timeout=timeout)
    return runner(path, arguments)


# --- the bounded cache -----------------------------------------------------------------


class GitObservatory:
    """One bounded snapshot per configured repository, refreshed on the
    observer's clock at a floor of `refresh_floor` seconds and re-aged at read
    time. Serving a browser or SSE request never triggers a git invocation;
    nothing here is a second durable event store — the cache is a reading,
    refreshed or aged, and nothing is written anywhere."""

    def __init__(self, repositories: "dict[str, GitRepository]", *,
                 runner=None, refresh_floor: float = GIT_REFRESH_FLOOR_SECONDS,
                 timeout: float = GIT_TIMEOUT_SECONDS,
                 freshness_after: float = GIT_FRESHNESS_SECONDS,
                 clock=time.time) -> None:
        if not (isinstance(refresh_floor, (int, float)) and math.isfinite(refresh_floor)
                and refresh_floor >= 60.0):
            raise PreconditionError(
                "the git refresh floor is at least 60 seconds, so no browser request can "
                "make git run", found=repr(refresh_floor))
        self.repositories = dict(repositories)
        self.runner = runner if runner is not None else _default_runner
        self.refresh_floor = refresh_floor
        self.timeout = timeout
        self.freshness_after = freshness_after
        self.clock = clock
        self._cache: "dict[str, dict]" = {}
        self._last_refresh = float("-inf")

    def maybe_refresh(self, now_epoch: "float | None" = None) -> bool:
        """Refresh every configured repository's cached reading if the floor
        has passed since the last refresh. Returns whether a refresh happened.
        A repository whose observation refuses stays cached as its refusal —
        re-asked on the next floor, never on a request."""
        if now_epoch is None:
            now_epoch = self.clock()
        if now_epoch - self._last_refresh < self.refresh_floor:
            return False
        for repository in self.repositories.values():
            try:
                self._cache[repository.project_id] = _observe_repository(
                    repository, runner=self.runner, now_epoch=now_epoch,
                    timeout=self.timeout)
            except Exception as exc:  # an observation is a reading, never a crash
                self._cache[repository.project_id] = unavailable_reading(
                    f"the repository could not be observed: {type(exc).__name__}: "
                    f"{_clip(exc)}")
        self._last_refresh = now_epoch
        return True

    def reading_for(self, project_id: str, *, now_epoch: float) -> dict:
        """One project's Git reading, aged at read time from its own
        `observed_at`. Unconfigured projects are `UNAVAILABLE` with the reason
        named; a configured one is observed on the refresh clock (the first
        ask refreshes, because the floor has never passed)."""
        repository = self.repositories.get(project_id)
        if repository is None:
            return unavailable_reading(
                "no git repository is configured for this project, so no git reading "
                "exists")
        self.maybe_refresh(now_epoch)
        cached = self._cache.get(project_id)
        if cached is None:
            return unavailable_reading("no git reading has been observed yet")
        if cached["availability"] != "AVAILABLE":
            return cached
        out = dict(cached)
        observed = datetime.fromisoformat(cached["observed_at"])
        age = now_epoch - observed.timestamp()
        if age < 0:
            out["freshness"], out["age_seconds"] = "UNKNOWN", None
        else:
            out["age_seconds"] = int(age)
            out["freshness"] = ("FRESH" if age <= self.freshness_after else "STALE")
        return out
