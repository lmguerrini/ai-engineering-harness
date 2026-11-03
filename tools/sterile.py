"""A Git execution in which nothing the subject wrote is configuration.

`docs/RP2.5.0-DESIGN-A1-sterile-execution.md` and its successor
`docs/RP2.5.0-DESIGN-A2-nested-and-ambient.md` are the frozen designs this
implements, and `docs/RP2.5.0-RECURRENCE-MAP.md` is why it exists.

Fifteen repairs across 2.4.0 and 2.4.1 answered "which of this repository's
settings are dangerous?" — a question whose answer is an open set of keys,
verbs, flags, transports, option spellings and nested layouts, and whose
incompleteness runs somebody's program. This module answers a different
question:

    Every configuration source Git consults during a governed read is a file
    this harness created.

ONE READ IS THE DELIBERATE EXCEPTION, AND IT IS THE POINT OF THAT READ. A
`config` read's SUBJECT MATTER is the repository's own configuration: the
boundary directs Git at the subject's `config` on purpose, `--show-origin`
reports that file as the origin, and `config_with_origin` exists to say which
file each setting came from. What the sentence above governs is the
configuration that can change HOW GIT BEHAVES while answering, and no part of
the subject's configuration reaches that. Two independent certifications read
the sentence as universal and falsified it on this route, so the scope is
written here rather than left to be re-derived from `tools/gitread.py`.

`GIT_DIR` decides which files are local and worktree configuration, and the
caller chooses `GIT_DIR`. So the harness builds the git directory: its own
configuration root from a blank slate, the subject's objects attached rather
than copied, and every other git-directory entry carried as plain data.

**This build omits two categories by name: configuration roots, and the
subject's own programs.** Every route Git has for extending repository
configuration is declared from the subject's own `config`, so replacing that
root removes the whole graph. The complement is carried by enumerating the
directory, not by guessing which state the next Git feature will need. 2.4.1's
denylist and this module's former short state list both failed by growing one
missed name at a time.

Enumerating the directory is the right rule for STATE and the wrong rule for
PROGRAMS. `hooks/` holds executables the subject wrote, and carrying them made
an ordinary governed read run one: refreshing the constructed index fired
`post-index-change` outside the no-child barrier, with the subject's working
tree as its working directory. A program is not state, and this is the whole
of the exception — `_PROGRAM_ROOTS`.
"""

from __future__ import annotations

import errno
import os
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import instrument
from temp_scope import OwnedTempScope, TempScopeRefused
from errors import GitRefusal, IntegrityError
from instrument import BlastRadius

__all__ = [
    "STORAGE_KEYS",
    "where_is",
    "SterileRead",
    "build",
    "config_as_data",
    "config_records_as_data",
    "nested_repository_paths",
    "GitBinaryResolution",
    "resolve_git_binary",
]


#: `core.*` settings carried into the sterile config, because they describe how
#: the store and the working tree are ENCODED rather than what Git should run.
#:
#: This is an allowlist, and that is admissible here for a reason 2.4.1's
#: denylist could not claim: **a key missing from this set makes a read fail or
#: differ, and a key missing from a denylist runs a program.** None of these
#: values can name a program. Getting the set wrong is an availability or
#: answer-fidelity defect that the differential oracles catch by comparing
#: against real Git; it is never an execution.
#:
#: `core.autocrlf` and `core.eol` are here because an independent design reading
#: showed a clean CRLF working tree producing a full spurious diff without them.
STORAGE_KEYS = frozenset({
    "core.repositoryformatversion",
    "core.filemode",
    "core.symlinks",
    "core.ignorecase",
    "core.precomposeunicode",
    "core.bigfilethreshold",
    "core.autocrlf",
    "core.eol",
    "core.sparsecheckout",
    "core.sparsecheckoutcone",
})

#: Subject declarations which change the bytes a read reports but which the
#: constructed configuration cannot safely approximate. These are a closed
#: refusal surface, not additions to the storage grammar.
ANSWER_SHAPING_KEYS = frozenset({
    "core.excludesfile",
    "status.showuntrackedfiles",
    "core.attributesfile",
    "core.abbrev",
})

#: A configured content filter changes the index/work-tree comparison. Omitting
#: it made a clean file look modified and let ``diff`` print pre-clean content.
FILTER_PROGRAM_SETTINGS = frozenset({"clean", "smudge", "process"})


def _answer_shaping_key(name: str) -> bool:
    if name in ANSWER_SHAPING_KEYS:
        return True
    return name.startswith("submodule.") and name.endswith(".ignore")

#: Branch tracking is data about the subject's ref relationship, not a choice of
#: program or transport.  `status --porcelain=v2 --branch` asks Git to render it,
#: so replacing configuration without carrying these two values made the
#: constructed answer silently lose `branch.upstream` and `branch.ab`.  As with
#: STORAGE_KEYS, a missing entry can only make a read differ; it cannot execute.
BRANCH_TRACKING_KEYS = frozenset({"remote", "merge"})

#: A branch's remote name is resolved to its tracking ref through this mapping.
#: `remote.<name>.fetch` is refspec data, not an address or a program setting;
#: retaining just it lets porcelain render branch.upstream without handing Git a
#: URL, helper, or any other remote behaviour.
REMOTE_TRACKING_KEYS = frozenset({"fetch"})

#: These are configuration ROOTS, rather than ordinary git-directory state.
#:
#: Git only opens `config.worktree` after `extensions.worktreeConfig` in `config`
#: tells it to, and `include.path` and `includeIf` can only name another file from
#: `config`.  In other words every route by which the subject's configuration can
#: enter is declared in that one subject-owned root.  Replacing both roots with
#: the harness's generated `config` therefore excludes the whole graph; copying a
#: list of include keys could never make that claim.  These are root entries of
#: the git directory this build is replacing; a nested pathname named `config`
#: is ordinary state, not another configuration root for this Git invocation.
CONFIGURATION_ROOTS = frozenset({"config", "config.worktree"})

#: Executable programs the SUBJECT wrote, which are not state to reproduce.
#: `hooks/` holds programs, and a program carried into the constructed git
#: directory is a program Git will RUN — `post-index-change` fires when the
#: constructed index is refreshed, before the local no-child barrier exists.
#: Frozen 2.4.0 neutralised this with `core.hooksPath`; that closure was deleted
#: with the environment layer and nothing replaced it.  Enumerating the
#: directory is the right rule for STATE and the wrong rule for PROGRAMS.  The
#: excluded `hooks` entry is the root Git directory's hook search path; a nested
#: pathname named `hooks` is ordinary carried state for this invocation.
_PROGRAM_ROOTS = frozenset({"hooks"})

#: `commondir` is a layout pointer, not state to reproduce verbatim.  A linked
#: worktree's common and private directories are merged into one sterile directory;
#: carrying the pointer would send Git back to the subject's common directory.
_LAYOUT_MARKERS = frozenset({"commondir"})

#: What this module does outside itself. It writes, so it says why.
BLAST_RADIUS = BlastRadius(
    reads=("the named repository's git directory and working tree, as files",),
    writes=("a scratch directory this module creates and owns",),
    launches=("git",),
    because=(
        "a read that cannot be told to execute anything needs a git directory the "
        "subject did not write, and building one means writing files somewhere"
    ),
)


_XCODE_SELECT_LINK = "/var/db/xcode_select_link"
_COMMAND_LINE_TOOLS_GIT = "/Library/Developer/CommandLineTools/usr/bin/git"


@dataclass(frozen=True)
class GitBinaryResolution:
    """The absolute Git executable selected for one launch environment."""

    path: str
    source: str


def _regular_executable(path: str) -> bool:
    try:
        return stat.S_ISREG(os.stat(path).st_mode) and os.access(path, os.X_OK)
    except OSError:
        return False


def resolve_git_binary(environment: dict[str, str]) -> GitBinaryResolution:
    """Resolve Git without launching a helper; never reuse another environment's choice.

    An invalid RP_GIT is a refusal. On macOS, an unavailable direct binary
    leaves the system shim available and explicitly reports that fallback.
    """
    if "RP_GIT" in environment:
        override = environment["RP_GIT"]
        if not os.path.isabs(override):
            raise GitRefusal("RP_GIT must be an absolute path", RP_GIT=override)
        resolved = os.path.realpath(override)
        if not os.path.isfile(resolved):
            raise GitRefusal("RP_GIT must name an existing regular file", RP_GIT=override)
        if not os.access(resolved, os.X_OK):
            raise GitRefusal("RP_GIT must name an executable file", RP_GIT=override)
        if os.path.basename(resolved) != "git":
            raise GitRefusal("RP_GIT must resolve to a file named git", RP_GIT=override)
        return GitBinaryResolution(resolved, "override")

    found = shutil.which("git", path=environment.get("PATH", os.defpath))
    if found is None:
        raise GitRefusal("git could not be found on the launch PATH", PATH=environment.get("PATH", ""))
    resolved = os.path.realpath(found)
    if sys.platform != "darwin" or resolved != "/usr/bin/git":
        return GitBinaryResolution(resolved, "path")

    developer = environment.get("DEVELOPER_DIR")
    if developer and os.path.isabs(developer):
        candidate = os.path.join(developer, "usr", "bin", "git")
        if _regular_executable(candidate):
            return GitBinaryResolution(os.path.realpath(candidate), "developer-dir")
    try:
        selected = os.readlink(_XCODE_SELECT_LINK)
    except OSError:
        selected = ""
    if selected and os.path.isabs(selected):
        candidate = os.path.join(selected, "usr", "bin", "git")
        if _regular_executable(candidate):
            return GitBinaryResolution(os.path.realpath(candidate), "xcode-select-link")
    if _regular_executable(_COMMAND_LINE_TOOLS_GIT):
        return GitBinaryResolution(os.path.realpath(_COMMAND_LINE_TOOLS_GIT), "command-line-tools")
    return GitBinaryResolution(resolved, "shim-fallback")


def _git_directory(subject: Path) -> Path:
    """Where Git keeps this repository's own state, whatever shape `.git` is in."""
    dot = subject / ".git"
    if os.path.lexists(dot):
        if dot.is_file():
            # A linked worktree and a submodule both spell it this way.
            raw = dot.read_text(encoding="utf-8", errors="surrogateescape")
            _, _, target = raw.partition(":")
            target = target.strip()
            if not target:
                raise GitRefusal("the .git file names no git directory", repository=str(subject))
            return Path(target) if os.path.isabs(target) else (subject / target).resolve()
        if dot.is_dir():
            return dot
        # `Path.exists()` is false for a dangling symlink.  Treating that as an
        # absent `.git` made a directory that happened also to have `HEAD` and
        # `objects/` look bare, even though Git will first open the broken entry.
        raise GitRefusal(
            "the .git entry does not resolve to a git directory",
            repository=str(subject), entry=str(dot),
        )
    if (subject / "HEAD").is_file() and (subject / "objects").is_dir():
        return subject                       # a bare repository is its own git directory
    raise GitRefusal("that directory is not a git repository", repository=str(subject))


def _common_directory(gitdir: Path) -> Path:
    """The git directory whose refs and objects are shared, for a linked worktree."""
    marker = gitdir / "commondir"
    if not marker.is_file():
        return gitdir
    raw = marker.read_text(encoding="utf-8", errors="surrogateescape").strip()
    return Path(raw) if os.path.isabs(raw) else (gitdir / raw).resolve()


def where_is(repository) -> dict:
    """Where the SUBJECT's repository lives, answered from files rather than from Git.

    A governed read runs with `GIT_DIR` pointing at a directory this harness
    built, so `git rev-parse --git-dir`, `--git-common-dir` and `--show-toplevel`
    all answer about the BUILD. That is the correct answer to a different
    question, and three callers were asking this one: `activity` identifies a
    repository by its common directory in order to count it once, `pack_pin`
    separates a linked worktree from an ordinary checkout, and `design_record`
    locates a record inside the tree that governs it. Under the boundary all
    three would have got the scratch directory — `activity` counted one
    repository as six.

    So it is answered here, once, for all of them: the question is about the
    subject, so the subject is what is read. Nothing here runs a program.
    """
    subject = Path(repository).resolve()
    gitdir = _git_directory(subject)
    common = _common_directory(gitdir)
    return {
        "gitdir": str(gitdir),
        "common": str(common),
        "toplevel": str(subject),
        "linked_worktree": gitdir.resolve() != common.resolve(),
        "bare": _is_bare(subject),
    }


_CONFIG_VALUE_ESCAPES = frozenset({'"', "\\", "n", "t", "b"})


def _config_value_as_data(
    text: str, *, path: Path, line: int,
    protected_unquoted_whitespace: frozenset[int] = frozenset(),
) -> str:
    """Decode one Git configuration VALUE without asking Git to read it.

    Git strips whitespace only when it is outside quoted runs.  Keeping the
    provenance of each character until that trim is complete is important:
    applying ``str.strip`` after decoding loses whitespace that a pair of
    quotes deliberately preserved.  The accepted grammar deliberately owns
    only the five quoted escapes below.  Unquoted escapes are refused before
    this decoder runs rather than reproduced as another slice of Git's grammar.
    """
    characters: list[tuple[str, bool]] = []
    quoted = False
    quoted_boundary = 0
    index = 0
    escapes = {'"': '"', "\\": "\\", "n": "\n", "t": "\t", "b": "\b"}
    while index < len(text):
        character = text[index]
        if not quoted:
            if character in "#;":
                break
            if character == '"':
                quoted = True
            else:
                protected = (
                    index in protected_unquoted_whitespace
                    and any(one not in " \t\r" for one, _quoted in characters)
                )
                characters.append((character, protected))
            index += 1
            continue
        if character == '"':
            quoted = False
            # A quoted run remains syntax even when it emits no character. Git
            # preserves whitespace immediately before that empty run.
            quoted_boundary = len(characters)
            index += 1
            continue
        if character == "\\":
            if index + 1 == len(text) or text[index + 1] not in _CONFIG_VALUE_ESCAPES:
                _refuse_config(path, line, "a Git configuration value has an unaccepted escape")
            characters.append((escapes[text[index + 1]], True))
            index += 2
            continue
        characters.append((character, True))
        index += 1

    if quoted:
        _refuse_config(path, line, "a Git configuration value has an unclosed quote")

    leading = 0
    while characters and not characters[0][1] and characters[0][0] in " \t\r":
        characters.pop(0)
        leading += 1
    quoted_boundary = max(0, quoted_boundary - leading)
    while (len(characters) > quoted_boundary and not characters[-1][1]
           and characters[-1][0] in " \t\r"):
        characters.pop()
    return "".join(character for character, _quoted in characters)


def config_as_data(path: Path) -> dict:
    """Parse a Git config FILE as text, including Git's VALUE syntax.

    Nothing read here is ever handed to Git, so nothing here can execute. This is
    how the storage descriptors are learned and how a caller reads a repository's
    own settings — a remote's URL, say — without Git resolving them.  Values use
    Git's quoting, escaping and comment rules so these answer-bearing reads agree
    with ``git config --get`` rather than with an approximation of it.

    A repeated key collapses to its LAST value, which is what Git resolves for a
    single-valued setting.  A MULTI-valued key is a different question and this
    answer cannot carry it: use `config_values_as_data`.  A certification found
    `ls-remote origin` reporting the wrong repository's HEAD at exit 0 because
    the first of two `remote.origin.url` values was lost here.
    """
    return {name: found[-1] for name, found in config_values_as_data(path).items()}


def _config_value_as_text(value: str) -> str:
    """Render a decoded value back into Git's VALUE syntax, so it stays ONE value.

    `_config_value_as_data` DECODES `\\n`, `\\t` and `\\b` into real control
    characters. Writing that decoded text back verbatim let a subject's value
    carry a real newline into the configuration root this build owns, and every
    line after it was a configuration line the SUBJECT wrote — including
    `core.hooksPath`, which is half the hook closure and which sorts after the
    harness's own entry, so the subject's line won. A blind certification drove
    that to `ls-remote` answering at exit 0 with the subject's program having
    run. Parsing and rendering must be inverses; this is the missing half.
    """
    escaped = (value.replace("\\", "\\\\").replace('"', '\\"')
                    .replace("\n", "\\n").replace("\t", "\\t").replace("\b", "\\b"))
    return f'"{escaped}"'


_CONFIG_HORIZONTAL_WHITESPACE = " \t"


def _refuse_config(path: Path, line: int, cause: str, **detail: object) -> None:
    """Refuse an unlisted configuration spelling with a useful location."""
    raise GitRefusal(cause, configuration=str(path), line=line, **detail)


def _physical_config_lines(text: str):
    """Yield ``(number, text)`` for LF/CRLF physical lines only.

    Configuration is deliberately read as bytes and decoded with
    ``surrogateescape`` before this function runs.  Do not use
    ``str.splitlines`` here: Git does not turn form feed, a Unicode separator,
    or a bare CR into a line boundary.  A CR is removed only when it is the CR
    half of a CRLF spelling.
    """
    physical = text.split("\n")
    for number, raw in enumerate(physical, 1):
        if number < len(physical) and raw.endswith("\r"):
            raw = raw[:-1]
        yield number, raw


def _ends_with_an_odd_number_of_backslashes(value: str) -> bool:
    """Whether the final backslash is a physical-line continuation marker."""
    trailing = 0
    for character in reversed(value):
        if character != "\\":
            break
        trailing += 1
    return trailing % 2 == 1


def _value_before_an_unquoted_comment(value: str) -> str:
    """Find a value's physical end without duplicating value decoding.

    This has just one job: a trailing slash in a comment is not a trailing
    slash in the value and cannot continue a physical line.  Decoding, quote
    validity, whitespace trimming, and the returned value all remain the work
    of `_config_value_as_data`.
    """
    quoted = False
    index = 0
    while index < len(value):
        character = value[index]
        if not quoted:
            if character in "#;":
                return value[:index]
            if character == '"':
                quoted = True
            index += 1
            continue
        if character == "\\":
            index += 2
            continue
        if character == '"':
            quoted = False
        index += 1
    return value


def _decode_trailing_value_backslashes(value: str) -> str:
    """Turn the non-continuation half of a trailing backslash run into data.

    This is physical-line handling, not a second value decoder.  Once an odd
    run has donated its last slash to the newline, each remaining pair denotes
    one literal trailing slash.  The established general value decoder remains
    responsible for all value quoting and escaping syntax.
    """
    trailing = 0
    for character in reversed(value):
        if character != "\\":
            break
        trailing += 1
    return value[:-trailing] + "\\" * (trailing // 2) if trailing else value


def _refuse_unaccepted_value_backslashes(parts: list[tuple[int, str]], *, path: Path) -> None:
    """Refuse escape syntax outside the deliberately accepted quoted subset.

    Git decodes its five recognised escapes whether or not the characters occur
    in quotes.  Mirroring that would add Git configuration grammar to this
    boundary.  A terminal physical-line run is retained for the established
    continuation rule; every other backslash must be one of those five escapes
    inside quotes.  The scan is validation only: it never gives unquoted
    escapes a meaning.
    """
    quoted = False
    for line, value in parts:
        index = 0
        while index < len(value):
            character = value[index]
            if not quoted:
                if character in "#;":
                    break
                if character == '"':
                    quoted = True
                    index += 1
                    continue
                if character == "\\":
                    # A final run is physical-line syntax.  It is normalised
                    # below before value decoding, so this does not make an
                    # unquoted escape into data syntax.
                    if all(one == "\\" for one in value[index:]):
                        break
                    _refuse_config(path, line, "a Git configuration value has an unaccepted escape")
                index += 1
                continue
            if character == '"':
                quoted = False
                index += 1
                continue
            if character == "\\":
                # A final run can donate its final slash to physical-line
                # continuation.  Any non-terminal spelling is a quoted escape
                # and must be one of the closed accepted set.
                if all(one == "\\" for one in value[index:]):
                    break
                if value[index + 1] not in _CONFIG_VALUE_ESCAPES:
                    _refuse_config(path, line, "a Git configuration value has an unaccepted escape")
                index += 2
                continue
            index += 1


def _config_section_as_data(header: str, *, path: Path, line: int) -> str:
    """Decode one section header from the finite configuration accept-list.

    A header has no continuation rule.  Its trailing comment is part of this
    parser rather than a pre-processing pass, which keeps a comment ending in a
    backslash from consuming the next header.
    """
    index = 0
    while index < len(header) and header[index] in _CONFIG_HORIZONTAL_WHITESPACE:
        index += 1
    if index == len(header) or header[index] != "[":
        _refuse_config(path, line, "a Git configuration section header is outside the accepted grammar")
    index += 1

    name_start = index
    while (index < len(header) and header[index].isascii()
           and (header[index].isalnum() or header[index] in ".-")):
        index += 1
    name = header[name_start:index]
    # Git still accepts this old spelling as a subsection, but the narrow
    # grammar owns only the explicit quoted-subsection form.  A dot would make
    # the spelling ambiguous, so it is refused by name rather than guessed.
    if not name or "." in name:
        _refuse_config(path, line, "a Git configuration section name is outside the accepted grammar",
                       header=header)

    subsection: str | None = None
    if index < len(header) and header[index] == "]":
        index += 1
    elif index < len(header) and header[index] in _CONFIG_HORIZONTAL_WHITESPACE:
        while index < len(header) and header[index] in _CONFIG_HORIZONTAL_WHITESPACE:
            index += 1
        if index == len(header) or header[index] != '"':
            _refuse_config(path, line, "a Git configuration section header is outside the accepted grammar",
                           header=header)
        index += 1
        decoded: list[str] = []
        while index < len(header):
            character = header[index]
            if character == '"':
                index += 1
                break
            if character == "\\":
                index += 1
                if index == len(header) or header[index] not in {'"', "\\"}:
                    _refuse_config(
                        path, line,
                        "a Git configuration subsection has an unaccepted escape",
                        header=header,
                    )
                decoded.append(header[index])
                index += 1
                continue
            decoded.append(character)
            index += 1
        else:
            _refuse_config(path, line, "a Git configuration section header is outside the accepted grammar",
                           header=header)
        if index == len(header) or header[index] != "]":
            _refuse_config(path, line, "a Git configuration section header is outside the accepted grammar",
                           header=header)
        index += 1
        subsection = "".join(decoded)
    else:
        _refuse_config(path, line, "a Git configuration section header is outside the accepted grammar",
                       header=header)

    while index < len(header) and header[index] in _CONFIG_HORIZONTAL_WHITESPACE:
        index += 1
    if index < len(header) and header[index] not in "#;":
        _refuse_config(path, line, "a Git configuration section header is outside the accepted grammar",
                       header=header)
    return name.lower() if subsection is None else f"{name.lower()}.{subsection}"


def _config_variable_as_data(raw: str, *, path: Path, line: int) -> tuple[str, str | None]:
    """Parse a variable declaration without interpreting its value yet."""
    index = 0
    while index < len(raw) and raw[index] in _CONFIG_HORIZONTAL_WHITESPACE:
        index += 1
    start = index
    if index == len(raw) or not raw[index].isascii() or not raw[index].isalpha():
        _refuse_config(path, line, "a Git configuration variable name is outside the accepted grammar",
                       variable=raw)
    index += 1
    while (index < len(raw) and raw[index].isascii()
           and (raw[index].isalnum() or raw[index] == "-")):
        index += 1
    name = raw[start:index].lower()

    # Git's normal writer uses whitespace around '=', so the bounded grammar
    # accepts horizontal separator whitespace while rejecting every other token.
    while index < len(raw) and raw[index] in _CONFIG_HORIZONTAL_WHITESPACE:
        index += 1
    if index == len(raw):
        return name, None
    if raw[index] != "=":
        _refuse_config(path, line, "a Git configuration variable line is outside the accepted grammar",
                       variable=raw)
    return name, raw[index + 1:]


def config_records_as_data(path: Path) -> list[tuple[str, str | None]]:
    """Accepted declarations as ``(name, value)`` records in file order.

    A declaration without ``=`` has ``None`` as its value; an explicit value is
    decoded by the same narrow value decoder used for every other configuration
    read.  This is the lossless representation of the parser's accepted input:
    it retains both the distinction between a bare declaration and ``true`` and
    repeated-key occurrences interleaved with other names.

    Nothing in this accessor widens the accepted grammar.  It is the parser
    behind the grouped data views below, with no additional Git syntax.
    """
    records: list[tuple[str, str | None]] = []
    section = ""
    path = Path(path)
    if not path.is_file():
        return records
    # Keep the physical bytes until decoding.  Text-mode reads can translate
    # CRLF before the narrow parser decides what a physical line is.
    raw = path.read_bytes()
    nul = raw.find(b"\0")
    if nul >= 0:
        _refuse_config(
            path,
            raw.count(b"\n", 0, nul) + 1,
            "a Git configuration contains a NUL byte",
        )
    text = raw.decode("utf-8", "surrogateescape")
    if text.startswith("\ufeff"):
        text = text[1:]                 # Git ignores one UTF-8 BOM at byte zero.

    physical = list(_physical_config_lines(text))
    index = 0
    while index < len(physical):
        number, raw = physical[index]
        line = raw.lstrip(_CONFIG_HORIZONTAL_WHITESPACE)
        if not line:
            index += 1
            continue
        if line.startswith(("#", ";")):
            # A comment is complete on its own physical line, even if it ends
            # in a backslash.  The same rule is deliberately true of headers.
            index += 1
            continue
        if line.startswith("["):
            section = _config_section_as_data(raw, path=path, line=number)
            index += 1
            continue
        if not section:
            _refuse_config(path, number, "a Git configuration variable appears before a section", variable=raw)
        key, value = _config_variable_as_data(raw, path=path, line=number)
        if value is None:
            records.append((f"{section}.{key}", None))
            index += 1
            continue

        value_parts = [value]
        source_value_parts = [(number, value)]
        protected_cr_parts: set[int] = set()
        # The old parser unfolded a line before knowing whether it was a value.
        # This test remains intentionally local to value parsing: an even run
        # is escaped backslashes, and no header or comment reaches this branch.
        while _value_before_an_unquoted_comment(value_parts[-1]).endswith("\\"):
            if not _ends_with_an_odd_number_of_backslashes(
                    _value_before_an_unquoted_comment(value_parts[-1])):
                break
            if (len(value_parts[-1]) > 1
                    and value_parts[-1][-2] in _CONFIG_HORIZONTAL_WHITESPACE):
                _refuse_config(
                    path, number,
                    "a Git configuration value has whitespace before a continuation",
                )
            if value_parts[-1].endswith("\r\\"):
                protected_cr_parts.add(len(value_parts) - 1)
            value_parts[-1] = value_parts[-1][:-1]
            index += 1
            if index == len(physical):
                _refuse_config(path, number, "a Git configuration value ends in an unfinished continuation")
            _next_number, next_raw = physical[index]
            value_parts.append(next_raw)
            source_value_parts.append((_next_number, next_raw))
        _refuse_unaccepted_value_backslashes(source_value_parts, path=path)
        decoded_parts = [_decode_trailing_value_backslashes(part) for part in value_parts]
        protected_positions: set[int] = set()
        offset = 0
        for part_index, part in enumerate(decoded_parts):
            if part_index in protected_cr_parts and part.endswith("\r"):
                protected_positions.add(offset + len(part) - 1)
            offset += len(part)
        value = "".join(decoded_parts)
        records.append((
            f"{section}.{key}",
            _config_value_as_data(
                value, path=path, line=number,
                protected_unquoted_whitespace=frozenset(protected_positions),
            ),
        ))
        index += 1
    return records


def config_values_as_data(path: Path) -> dict:
    """Every value of every accepted key, grouped without changing its value.

    Git keeps repeated keys rather than overwriting them, and which one it
    resolves depends on the key: the LAST for a single-valued setting, the FIRST
    of `remote.<name>.url` for the address a fetch contacts.  Deciding that is
    the caller's business, so this reports all of them and decides nothing.
    """
    values: dict = {}
    for name, value in config_records_as_data(path):
        # Keep the original grouped API's resolved-boolean presentation for a
        # bare declaration.  The record API retains the omitted ``=`` instead.
        values.setdefault(name, []).append("true" if value is None else value)
    return values


def _head_as_data(gitdir: Path, common: Path, limit: int = 10) -> str | None:
    """Resolve HEAD by reading files, following a symbolic-ref chain.

    A chain is legal — `HEAD -> refs/heads/a -> refs/heads/b` — and refusing one
    was an availability loss with no safety gain. Running out of hops resolves to
    nothing, which the caller turns into a refusal rather than into an answer.
    """
    head = gitdir / "HEAD"
    if not head.is_file():
        return None
    raw = head.read_text(encoding="utf-8", errors="surrogateescape").strip()
    seen: set = set()
    for _ in range(limit):
        if not raw.startswith("ref:"):
            return raw or None
        ref = raw.split(":", 1)[1].strip()
        if ref in seen:
            return None                      # a cycle is not a resolution
        seen.add(ref)
        loose = common / ref
        if loose.is_file():
            raw = loose.read_text(encoding="utf-8", errors="surrogateescape").strip()
            continue
        packed = common / "packed-refs"
        if packed.is_file():
            for line in packed.read_text(encoding="utf-8", errors="surrogateescape").splitlines():
                if line.startswith(("#", "^")):
                    continue
                parts = line.split(None, 1)
                if len(parts) == 2 and parts[1].strip() == ref:
                    return parts[0]
        return None
    return None


#: The ref backend this build imports by copying files. Git has one other today
#: (`reftable`), and a repository declares a non-default one with
#: `extensions.refstorage`.
REPRODUCIBLE_REF_STORAGE = "files"


def _ref_store_is_reproducible(gitdir: Path, common: Path) -> bool:
    """Whether copying `refs/`, `packed-refs` and `HEAD` reproduces this ref store.

    **This is the discrimination the HEAD round trip needs, and the first version
    got it wrong in both directions.** It asked whether the repository was
    "unborn", inferred from an absence — which let a `reftable` subject through
    (no `refs/` files, so it looked unborn) and later refused an ordinary
    repository whose HEAD points at a branch nobody has created, where the build
    reproduces the subject *exactly* and `ls-files` never needed HEAD at all.

    An absence is not evidence. What matters is whether the store this build
    knows how to copy is the store the subject uses, which the subject states.
    An unrecognised backend refuses, so a future one fails closed.
    """
    if (common / "reftable").exists() or (gitdir / "reftable").exists():
        return False
    declared = config_as_data(common / "config").get("extensions.refstorage")
    return declared is None or declared.strip().lower() == REPRODUCIBLE_REF_STORAGE


def _enabled(value: str | None) -> bool:
    """The Git boolean spellings relevant to configuration-root selection."""
    return (value or "").strip().lower() in {"true", "yes", "on", "1"}


def _write_config(
    into: Path, common: Path, gitdir: Path, *, bare: bool,
    refuse_answer_shaping: bool = False,
) -> None:
    """The only configuration Git will read, written from a blank slate.

    ``config.worktree`` is a configuration root, not a file to copy.  Its
    storage descriptors nevertheless describe the subject's working tree, and
    Git layers them after the common configuration when that root is enabled.
    Carry those safe descriptors in the same order while leaving every other
    setting outside the constructed configuration.
    """
    common_declared = config_as_data(common / "config")
    declared = dict(common_declared)
    # The same declarations, keeping every value a repeated key carries. The
    # single-valued view above still decides what is PRESENT and what a storage
    # descriptor resolves to; this one is what the carried-verbatim sections are
    # written from, so a multi-valued setting reaches Git whole.
    all_declared = config_values_as_data(common / "config")
    # AN INCLUDE IN THE MAIN CONFIG IS REFUSED, EXACTLY AS ONE IN AN ACTIVE
    # `config.worktree` IS.
    #
    # This root is replaced, not copied, so an `include.path` here is a
    # configuration file whose contents never reach the constructed directory.
    # The storage descriptors in it are then simply absent, and Git answers
    # about DIFFERENT storage semantics without saying so: a certification
    # declared `core.autocrlf` through an include and got a clean tracked file
    # reported as modified, at exit 0. Frozen 2.4.0 refuses such a repository,
    # so refusing is the floor's own answer and not a reduction; following the
    # include instead would mean reimplementing Git's include resolution, which
    # is a configuration source this build would then have to own.
    if any(
        name == "include.path"
        or (name.startswith("includeif.") and name.endswith(".path"))
        for name in common_declared
    ):
        raise GitRefusal(
            "this repository's configuration includes another configuration file, so its "
            "storage descriptors cannot be reproduced as a partial configuration",
            configuration=str(common / "config"),
        )
    if _enabled(common_declared.get("extensions.worktreeconfig")):
        worktree_declared = config_as_data(gitdir / "config.worktree")
        if any(
            name == "include.path"
            or (name.startswith("includeif.") and name.endswith(".path"))
            for name in worktree_declared
        ):
            raise GitRefusal(
                "the active config.worktree includes another configuration file, so its "
                "storage descriptors cannot be copied as a partial configuration",
                configuration=str(gitdir / "config.worktree"),
            )
        declared.update(worktree_declared)
        # MERGE, DO NOT REPLACE. `dict.update` swaps the whole value LIST, so a
        # key declared in BOTH roots lost the main config's values entirely --
        # the third instance of the repeated-key class, found by certification.
        for name, found in config_values_as_data(gitdir / "config.worktree").items():
            all_declared.setdefault(name, [])
            all_declared[name] = all_declared[name] + found
    filter_programs = sorted(
        name for name in all_declared
        if name.startswith("filter.")
        and name.rpartition(".")[2] in FILTER_PROGRAM_SETTINGS
    )
    if refuse_answer_shaping and filter_programs:
        raise GitRefusal(
            "this repository declares a content filter which shapes work-tree answers, "
            "and the sterile configuration cannot omit or execute it",
            configuration=str(common / "config"),
            keys=", ".join(filter_programs),
        )
    answer_shaping = sorted(name for name in all_declared if _answer_shaping_key(name))
    if refuse_answer_shaping and answer_shaping:
        raise GitRefusal(
            "this repository declares answer-shaping configuration which the sterile "
            "configuration cannot reproduce",
            configuration=str(common / "config"),
            keys=", ".join(answer_shaping),
        )
    core = {
        name[len("core."):]: value
        for name, value in declared.items()
        if name in STORAGE_KEYS and name.startswith("core.")
    }
    core.setdefault("repositoryformatversion", "0")
    # A bare subject has no working tree.  Giving its constructed git directory
    # ``core.bare = false`` makes Git reinterpret the subject's metadata as a
    # working tree, refusing history reads and inventing untracked internals.
    core["bare"] = "true" if bare else "false"
    # Git looks for hooks in `core.hooksPath`, falling back to `$GIT_DIR/hooks`.
    # `_PROGRAM_ROOTS` keeps the subject's programs out of the constructed
    # directory; this closes the other half, so a `hooksPath` the subject
    # declared cannot reach outside it either.  Crucially, this is a SIBLING of
    # the copied git directory, not an entry inside it: `_copy_git_state`
    # carries subject state by enumeration, so a subject-owned `empty-hooks/`
    # must have no path to the directory Git is told to search.  `into.parent`
    # is this build's scratch directory for both the main and nested views.
    # An empty directory this build owns, rather than `/dev/null`, keeps the
    # mechanism the same on a platform without that device.
    empty_hooks = into.parent / "empty-hooks"
    empty_hooks.mkdir(parents=True, exist_ok=True)
    core["hookspath"] = str(empty_hooks)
    lines = ["[core]\n"] + [f"\t{key} = {_config_value_as_text(value)}\n"
                        for key, value in sorted(core.items())]
    # `objectFormat` describes the common object store's encoding.  It is read
    # from `config`, not `config.worktree`, so only the common declaration may
    # describe the alternates attached below.  `worktreeConfig` does NOT belong
    # here: it declares a second configuration root.  Carrying it would make our
    # generated `config` ask Git to read the subject's `config.worktree`,
    # defeating replacement of the root before an include or key-level check
    # could help.
    extensions = {
        name[len("extensions."):]: value
        for name, value in common_declared.items()
        if name == "extensions.objectformat"
    }
    if extensions:
        lines.append("[extensions]\n")
        lines += [f"\t{key} = {_config_value_as_text(value)}\n"
                  for key, value in sorted(extensions.items())]
    branch_tracking: dict[str, dict[str, str]] = {}
    for name, value in declared.items():
        if not name.startswith("branch."):
            continue
        branch, separator, setting = name[len("branch."):].rpartition(".")
        if separator and setting in BRANCH_TRACKING_KEYS:
            branch_tracking.setdefault(branch, {})[setting] = all_declared.get(name, [value])
    for branch, settings in sorted(branch_tracking.items()):
        lines.append(f'[branch "{branch}"]\n')
        lines += [f"\t{key} = {_config_value_as_text(one)}\n"
                  for key, found in sorted(settings.items()) for one in found]
    # CARRIED VERBATIM MEANS EVERY VALUE, IN FILE ORDER.
    #
    # `remote.<name>.fetch` is multi-valued: Git uses the WHOLE refspec list to
    # decide a branch's upstream. Reconstructing this section from the
    # single-valued view kept only the last one, and an ordinary
    # `status --porcelain=v2 --branch` then answered with no `branch.upstream`
    # and no `branch.ab` at exit 0 — a false answer, not a refusal, and a
    # regression against the floor. A certification found it in the neighbour of
    # the `remote.<name>.url` repair, which is where a second instance of a
    # class this shape belongs. `core` and `extensions` above stay single-valued
    # deliberately: they are storage descriptors this build OWNS, and Git
    # resolves the last value for them, which is what it is given.
    remote_tracking: dict[str, dict[str, list]] = {}
    for name, value in declared.items():
        if not name.startswith("remote."):
            continue
        remote, separator, setting = name[len("remote."):].rpartition(".")
        if separator and setting in REMOTE_TRACKING_KEYS:
            remote_tracking.setdefault(remote, {})[setting] = all_declared.get(name, [value])
    for remote, settings in sorted(remote_tracking.items()):
        lines.append(f'[remote "{remote}"]\n')
        lines += [f"\t{key} = {_config_value_as_text(one)}\n"
                  for key, found in sorted(settings.items()) for one in found]
    (into / "config").write_text("".join(lines), encoding="utf-8")


def _ignore_git_directory_root_entries(root: Path):
    """Return an ignore rule for entries Git interprets only at its directory root.

    ``shutil.ignore_patterns`` compares basenames at every depth.  That is too
    broad for names such as ``config``, ``hooks``, and ``objects``: loose refs
    are legal below ``refs/`` with exactly those names.  The names below remain
    the complete excluded set; only their position, the root being copied, is
    part of the rule.
    """
    excluded = CONFIGURATION_ROOTS | _PROGRAM_ROOTS | _LAYOUT_MARKERS | {"objects"}

    def ignore(directory: str, names: list[str]) -> set[str]:
        return set(names) & excluded if Path(directory) == root else set()

    return ignore


def _copy_git_state(source: Path, into: Path) -> None:
    """Carry every git-directory file except configuration roots and objects.

    The object database is carried by attachment below: copying it would make
    every governed read proportional to repository size.  Every other entry is
    copied by the directory's own enumeration, not by a growing list of names.
    That is why reflogs, pseudorefs, grafts, and state Git adds later arrive
    without this boundary having to predict them.
    """
    if not source.is_dir():
        return
    try:
        # State is copied as data, not as topology.  In particular an index
        # symlink would otherwise remain a route from the scratch pathname to
        # a subject-owned target when the constructed index is refreshed.
        # Match copytree's symlinks=False data semantics without its metadata
        # helpers: copy2/copystat also copy BSD st_flags, and the latter runs on
        # every directory.  The constructed tree gets bytes, mode and times;
        # flags are never read back into it.
        _copy_git_directory(source, into, _ignore_git_directory_root_entries(source))
        _make_copied_state_writable(into)
        _materialise_symbolic_refs(source, into)
    except (OSError, shutil.Error, _GitStateCopyFailure) as exc:
        failing_path = exc.path if isinstance(exc, _GitStateCopyFailure) else None
        cause = exc.cause if isinstance(exc, _GitStateCopyFailure) else exc
        if failing_path is not None and os.path.islink(failing_path):
            explanation = "a dangling or unreadable symbolic link is refused rather than skipped"
        elif isinstance(cause, OSError) and (
                isinstance(cause, PermissionError) or cause.errno in (errno.EPERM, errno.EACCES)):
            flags = 0
            if failing_path is not None:
                try:
                    flags = getattr(failing_path.lstat(), "st_flags", 0)
                except OSError:
                    pass
            flag_names = [name for name in ("UF_IMMUTABLE", "UF_APPEND")
                          if flags & getattr(stat, name, 0)]
            flag_detail = f" ({', '.join(flag_names)})" if flag_names else ""
            explanation = (f"the git-directory entry could not be read or written{flag_detail} "
                           f"({type(cause).__name__}: {cause})")
        else:
            errno_detail = (f"; errno {cause.errno}: {cause.strerror}"
                            if isinstance(cause, OSError) and cause.errno is not None else "")
            explanation = f"{type(cause).__name__}{errno_detail}"
        raise GitRefusal(
            f"the git-directory state could not be materialised as plain files; {explanation}",
            source=str(source), because=f"{type(cause).__name__}: {cause}",
        ) from cause


class _GitStateCopyFailure(Exception):
    """Carry the source entry and underlying failure to the refusal boundary."""

    def __init__(self, path: Path, cause: BaseException):
        self.path = path
        self.cause = cause
        super().__init__(str(cause))


def _copy_mode_and_times(source: Path, destination: Path, *, follow_symlinks: bool = True) -> None:
    """Copy the metadata this boundary carries, deliberately excluding st_flags."""
    info = source.stat() if follow_symlinks else source.lstat()
    os.chmod(destination, stat.S_IMODE(info.st_mode), follow_symlinks=follow_symlinks)
    os.utime(destination, ns=(info.st_atime_ns, info.st_mtime_ns), follow_symlinks=follow_symlinks)


def _copy_git_directory(source: Path, destination: Path, ignore) -> None:
    """copytree's directory/data behavior with explicit flag-free metadata handling."""
    if not destination.exists():
        destination.mkdir()
    names = os.listdir(source)
    excluded = ignore(str(source), names)
    for name in names:
        if name in excluded:
            continue
        source_entry, destination_entry = source / name, destination / name
        try:
            if source_entry.is_dir():  # follows directory symlinks, as copytree(symlinks=False) does
                _copy_git_directory(source_entry, destination_entry, ignore)
            else:
                shutil.copyfile(source_entry, destination_entry, follow_symlinks=True)
                _copy_mode_and_times(source_entry, destination_entry)
        except OSError as exc:
            raise _GitStateCopyFailure(source_entry, exc) from exc
    _copy_mode_and_times(source, destination)


def _make_copied_state_writable(root: Path) -> None:
    """Give the harness owner write access to its copied scratch state.

    The explicit copy carries source modes. The destination is a private
    construction which the harness must finish writing. A read-only subject
    stays read-only while its plain-file scratch copy becomes owner-writable.
    Existing execute bits are preserved and no file becomes executable.
    """
    for directory, _directories, files in os.walk(root, followlinks=False):
        here = Path(directory)
        here.chmod(here.stat().st_mode | stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
        for name in files:
            carried = here / name
            carried.chmod(carried.stat().st_mode | stat.S_IRUSR | stat.S_IWUSR)


def _materialise_symbolic_refs(source: Path, into: Path) -> None:
    """Preserve a symlinked symbolic ref without preserving the symlink.

    A symlinked ``HEAD`` or loose ref is a symbolic reference in Git's state,
    not merely an alternate spelling for the target file's bytes.  Dereferencing
    it into a hash makes a branch look detached.  Its ordinary-file equivalent
    is ``ref: <target>``, which carries the same reference relationship while
    keeping every entry in the constructed directory materialised.
    """
    source_root = source.resolve()
    for root, directories, files in os.walk(source, followlinks=False):
        for name in [*directories, *files]:
            original = Path(root) / name
            if not original.is_symlink():
                continue
            relative = original.relative_to(source)
            if relative != Path("HEAD") and relative.parts[:1] != ("refs",):
                continue
            try:
                target = original.resolve(strict=True)
                reference = target.relative_to(source_root)
            except (OSError, ValueError):
                continue
            if target.is_file():
                (into / relative).write_text(
                    f"ref: {reference.as_posix()}\n", encoding="utf-8",
                )


def build_git_directory(
    subject: Path, into: Path, *, refuse_answer_shaping: bool = False,
) -> tuple:
    """Construct a git directory the harness owns over the subject's object store."""
    subject = Path(subject).resolve()
    gitdir = _git_directory(subject)
    common = _common_directory(gitdir)
    if into.exists():
        raise IntegrityError("sterile git directory already exists inside scratch scope", path=str(into))
    (into / "objects" / "info").mkdir(parents=True)
    # A linked worktree divides its state between `common` and `gitdir`.  The
    # sterile directory deliberately has no such division, so carry both in the
    # order Git layers them: common state first, then this worktree's state.
    _copy_git_state(common, into)
    if gitdir.resolve() != common.resolve():
        _copy_git_state(gitdir, into)
    _write_config(
        into, common, gitdir, bare=_is_bare(subject),
        refuse_answer_shaping=refuse_answer_shaping,
    )
    # Objects are ATTACHED, never copied: a release-sized repository would
    # otherwise pay its whole size on every read.
    alternates = [str(common / "objects")]
    chained = common / "objects" / "info" / "alternates"
    if chained.is_file():
        alternates += [
            line if Path(line).is_absolute() else str((common / "objects" / line).resolve())
            for line in chained.read_text(encoding="utf-8", errors="surrogateescape").splitlines()
            if line.strip()
        ]
    (into / "objects" / "info" / "alternates").write_text("\n".join(alternates) + "\n", encoding="utf-8")
    return into, _head_as_data(gitdir, common), _ref_store_is_reproducible(gitdir, common)


#: The name Git opens a repository from in a working tree. Compared through the
#: FILESYSTEM rather than as a string, because the two are not the same question.
DOT_GIT = ".git"


def dot_git_name(here: Path, names) -> "str | None":
    """The on-disk spelling of the entry Git will open as `.git` in `here`.

    `os.path.lexists(here / ".git")` is answered by the filesystem, and a
    case-insensitive volume answers it YES for `.GIT` and `.Git` as well. Asking
    the same question a second way, by comparing a walked name to the literal
    `".git"`, gave a different answer -- so the detector saw a nested repository
    that the copier then reproduced into the view verbatim, and the build tried
    to install its own `.git` over a name that already existed. One question, one
    answer, and the answer comes from the filesystem that Git will itself consult.

    Returns None where Git would not find a repository here at all, which on a
    case-SENSITIVE volume is exactly what `.GIT` means.
    """
    probe = here / DOT_GIT
    if not os.path.lexists(probe):
        return None
    try:
        target = os.lstat(probe)
    except OSError:
        return DOT_GIT
    for name in names:
        try:
            if os.path.samestat(os.lstat(here / name), target):
                return name
        except OSError:
            continue
    return DOT_GIT


def _refuse_unreadable(error: OSError) -> None:
    """`os.walk` swallows a directory it cannot read and simply yields less.

    A view built from a walk that skipped one is a SMALLER TREE than the subject,
    and Git answers confidently about it: a tracked file under an unreadable
    directory came back reported as DELETED while real Git said nothing. That is a
    wrong answer at exit 0 produced by an inability to look, which is the state this
    design refuses rather than answers.
    """
    raise GitRefusal(
        "a directory inside the working tree could not be read, so the view would be a "
        "smaller tree than the subject and every answer taken from it would describe a "
        "repository that is not there",
        path=str(getattr(error, "filename", "") or "(unknown)"),
        because=f"{type(error).__name__}: {error}",
    )


def nested_repository_paths(subject: Path) -> list:
    """Every directory under the subject that carries an entry named `.git`.

    **The NAME decides and the kind never does.** `.git` is the only name Git
    opens a repository from in a working tree; the other way in is `GIT_DIR`,
    which is ours. An earlier version asked whether `.git` was a directory or a
    file, and a `.git` that was a SYMLINK to a directory was classified as an
    ordinary directory symlink, copied into the view as it stood, and pointed Git
    straight back at the subject's own configuration — which Git ran. An
    independent design reading found that with a marker on disk before any of
    this was implemented.
    """
    subject = Path(subject).resolve()
    found: list = []
    for root, directories, files in os.walk(subject, followlinks=False,
                                            onerror=_refuse_unreadable):
        here = Path(root)
        relative = here.relative_to(subject)
        if ".git" in relative.parts:
            directories[:] = []
            continue
        entry = dot_git_name(here, list(directories) + list(files))
        if entry in directories:
            directories[:] = [name for name in directories if name != entry]
        if entry in files:
            files[:] = [name for name in files if name != entry]
        if relative != Path(".") and entry is not None:
            found.append(relative)
    return found


def _build_view(subject: Path, scratch: Path, scope: OwnedTempScope | None = None) -> Path:
    """A working tree in which no `.git` is one the subject wrote."""
    subject = Path(subject).resolve()
    view = scratch / "view"
    if view.exists():
        raise IntegrityError("sterile view already exists inside scratch scope", path=str(view))
    view.mkdir(parents=True)
    nested: list = []
    for root, directories, files in os.walk(subject, followlinks=False,
                                            onerror=_refuse_unreadable):
        here = Path(root)
        relative = here.relative_to(subject)
        if ".git" in relative.parts:
            directories[:] = []
            continue
        (view / relative).mkdir(parents=True, exist_ok=True)
        # THE NAME FIRST, before anything classifies it, and removed from both
        # lists so that no later branch can reproduce it. The directory-symlink
        # branch below is exactly the branch that used to. The name is resolved
        # through the filesystem, so a case-insensitive volume's `.GIT` is removed
        # here rather than copied and then collided with.
        entry = dot_git_name(here, list(directories) + list(files))
        if entry in directories:
            directories[:] = [name for name in directories if name != entry]
        if entry in files:
            files[:] = [name for name in files if name != entry]
        if relative != Path(".") and entry is not None:
            nested.append(relative)
        for name in list(directories):
            source = here / name
            if source.is_symlink():
                # A directory symlink is a symlink. Materialising it as a real
                # directory made the view lie about the tree it stands for.
                directories[:] = [entry for entry in directories if entry != name]
                destination = view / relative / name
                if not os.path.lexists(destination):
                    os.symlink(os.readlink(source), destination)
                    if scope is not None:
                        scope.register_symlink(destination)
        for name in files:
            source, destination = here / name, view / relative / name
            if os.path.lexists(destination):
                continue
            if source.is_symlink():
                # THE SYMLINK BRANCH RUNS FIRST, BECAUSE `os.link` NEVER FAILS ON ONE.
                #
                # `os.link` follows symlinks by default, so it succeeded and made a
                # hard link to the TARGET -- a committed symlink arrived in the view
                # as an ordinary file. Git compared mode 100644 against the 120000
                # in the index and reported `T` for a typechange the subject does
                # not have, and `diff` invented a deleted file mode. The handling
                # was already written, and it sat in an `except OSError` that the
                # one case needing it could never reach. Deciding by what the entry
                # IS, before attempting anything, is the same order the `.git` name
                # check uses above, and for the same reason.
                os.symlink(os.readlink(source), destination)
                if scope is not None:
                    scope.register_symlink(destination)
                continue
            # A hard link changes the source file's ctime.  In a tree that also
            # contains a nested repository, that makes a later Git read re-stat
            # an outer-tracked path below the nested boundary and report it
            # modified even though its bytes never changed.  The view must not
            # perturb the subject it represents, so regular files are copied with
            # their metadata rather than attached to it.
            shutil.copyfile(source, destination, follow_symlinks=False)
            _copy_mode_and_times(source, destination, follow_symlinks=False)
    built: set = set()
    for index, relative in enumerate(dict.fromkeys(nested)):
        try:
            inner, _, _ = build_git_directory(subject / relative, scratch / f"nested-{index}")
        except Exception as exc:                       # noqa: BLE001
            # A NESTED REPOSITORY THIS BUILD CANNOT REBUILD IS A REFUSAL. The
            # alternative leaves the subject's own git directory reachable from a
            # tree Git is about to read, which is the failure this design exists
            # to make impossible.
            raise GitRefusal(
                f"the repository at {relative} inside the working tree could not be rebuilt "
                f"sterile, so this read is refused rather than performed against configuration "
                f"the subject wrote. `probe` reports a refusal by its cause alone, so the path "
                f"is named there and not only in the detail",
                repository=str(subject), nested=str(relative),
                because=f"{type(exc).__name__}: {exc}",
            ) from exc
        dot_git = view / relative / ".git"
        os.symlink(inner, dot_git)
        if scope is not None:
            scope.register_symlink(dot_git)
        built.add(inner.resolve())
    _every_git_in_the_view_is_ours(view, built)
    return view


def _every_git_in_the_view_is_ours(view: Path, built: set) -> None:
    """The post-condition, established by looking rather than by trusting the loop.

    The loop above is an argument; this is the evidence. If a `.git` reaches the
    view by a route nobody predicted, the read refuses instead of running whatever
    the configuration behind it names.
    """
    # MEMBERSHIP, NOT LOCATION. Checking only that a `.git` resolves somewhere
    # under the scratch directory passes a `.git` that was COPIED there with the
    # subject's own configuration inside it. The set of directories this build
    # actually made is the only thing that establishes what it claims.
    for root, directories, files in os.walk(view, followlinks=False):
        # The SAME predicate the build used. Comparing the walked name to the
        # literal `".git"` here would skip the spelling a case-insensitive volume
        # resolves, which is the one route by which a `.git` the build did not
        # make could sit in the view unexamined.
        name = dot_git_name(Path(root), list(directories) + list(files))
        if name is not None:
            here = Path(root) / name
            try:
                resolved = here.resolve(strict=True)
            except OSError as exc:
                raise IntegrityError(
                    "a .git in the constructed working tree does not resolve, so this build "
                    "cannot establish that Git will not read configuration the subject wrote",
                    entry=str(here), because=str(exc),
                ) from exc
            if resolved not in built:
                raise IntegrityError(
                    "a .git in the constructed working tree is not one this build made, so Git "
                    "could read configuration the subject wrote",
                    entry=str(here), resolves_to=str(resolved),
                    built=", ".join(sorted(str(one) for one in built)) or "nothing",
                )
            if name in directories:
                directories[:] = [entry for entry in directories if entry != name]


@dataclass
class SterileRead:
    """One constructed environment, and the directory a command should run in."""

    scratch: Path
    gitdir: Path
    worktree: Path | None
    cwd: Path
    environment: dict = field(default_factory=dict)
    head: str | None = None
    scope: OwnedTempScope | None = None

    def discard(self) -> None:
        self.discard_outcome()

    def discard_outcome(self) -> "TempScopeRefused | None":
        """Discard, returning the recorded refusal, or None when the scratch went."""
        # A refusal to remove the scratch never fails a read that has already
        # answered: it is recorded in the ledger and the residue is left in place.
        if self.scope is not None:
            return self.scope.close_leaving_residue()
        return None


def _environment(scratch: Path, gitdir: Path, worktree: Path | None, cwd: Path, overlay: dict | None,
                 extra_config: dict | None) -> dict:
    empty_config = scratch / "empty-config"
    empty_config.write_text("", encoding="utf-8")
    # HOME AND XDG_CONFIG_HOME POINT AT AN EMPTY DIRECTORY THIS BUILD OWNS.
    # `GIT_CONFIG_GLOBAL` redirects the global CONFIG file and nothing else, so
    # the operator's `~/.config/git/ignore` and `~/.config/git/attributes` were
    # still read — files `git config --show-scope` never lists, so the invariant's
    # own check could not see them. An independent design reading showed a
    # governed `status` silently dropping an untracked file because of one.
    # Removing the directory they live in removes the class, including whatever a
    # later Git puts there, rather than naming two keys and waiting for a third.
    home = scratch / "empty-home"
    home.mkdir(exist_ok=True)
    environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    environment.update({
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home),
        # A real empty file rather than `/dev/null`, so the mechanism is the same
        # on a platform that has no such device.
        "GIT_CONFIG_GLOBAL": str(empty_config),
        "GIT_CONFIG_SYSTEM": str(empty_config),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_TERMINAL_PROMPT": "0",
        # Git preserves the spelling it was handed for `--git-dir`, while
        # `--absolute-git-dir` resolves it.  A relative scratch spelling gives
        # `_run` one general pathname-rebasing rule for both answers instead of
        # a growing list of rev-parse option spellings.
        "GIT_DIR": os.path.relpath(gitdir, cwd),
        "GIT_INDEX_FILE": str(gitdir / "index"),
    })
    if worktree is not None:
        environment["GIT_WORK_TREE"] = str(worktree)
    if extra_config:
        environment["GIT_CONFIG_COUNT"] = str(len(extra_config))
        for index, (key, value) in enumerate(sorted(extra_config.items())):
            environment[f"GIT_CONFIG_KEY_{index}"] = key
            environment[f"GIT_CONFIG_VALUE_{index}"] = value
    # An overlay may ADD an ordinary environment variable, but it must never
    # replace a value this build constructed.  Take the protected names from
    # the finished mapping, rather than duplicating the environment above: a
    # new harness-owned variable is protected as soon as it is added there.
    #
    # Git names are closed by default even when this build did not set one.
    # Trace2 is the one deliberate exception: `_run` validates its path before
    # supplying the no-child witness, and composed reads carry that same
    # caller-requested witness through every primitive.
    overlay = overlay or {}
    replaced = sorted(name for name in overlay if name in environment)
    undelegated_git = sorted(
        name for name in overlay
        if name.startswith("GIT_") and name != "GIT_TRACE2_EVENT"
    )
    if replaced or undelegated_git:
        reasons = []
        if replaced:
            reasons.append("replaces harness-owned " + ", ".join(replaced))
        if undelegated_git:
            reasons.append("sets undelegated Git name " + ", ".join(undelegated_git))
        raise GitRefusal(
            "the environment overlay is refused: " + "; ".join(reasons),
            replaced=", ".join(replaced) or "(none)",
            undelegated_git=", ".join(undelegated_git) or "(none)",
        )
    environment.update(overlay)
    return environment


def build(repository, *, needs_working_tree: bool = True, overlay: dict | None = None,
          extra_config: dict | None = None, timeout: float = 30.0,
          refuse_answer_shaping: bool = False) -> SterileRead:
    """Construct the environment a governed read runs in, or refuse.

    `needs_working_tree` is false for a question about objects, refs or history,
    which is the cheap path: no working tree is constructed and none is offered.
    """
    subject = Path(repository).resolve()
    try:
        scope = OwnedTempScope(prefix="rp-sterile-")
    except TempScopeRefused as exc:
        raise GitRefusal("the sterile construction has no declared owned temporary scope",
                         repository=str(subject), reason=str(exc)) from exc
    scratch = scope.path
    try:
        gitdir, head, reproducible = build_git_directory(
            subject, scratch / "sterile.git",
            refuse_answer_shaping=refuse_answer_shaping,
        )
        worktree: Path | None = None
        cwd = subject
        constructed_view = False
        if needs_working_tree and not _is_bare(subject):
            source_worktree = _declared_worktree(subject) or subject
            # The view exists for one reason: Git opens a repository it finds in
            # the working tree. Where there is none to find, the subject's own
            # tree is used and the view costs nothing.
            if nested_repository_paths(source_worktree):
                worktree = _build_view(source_worktree, scratch, scope=scope)
                scope.seal_copied_tree(worktree)
                cwd = worktree
                constructed_view = True
            else:
                worktree = source_worktree
                cwd = source_worktree
        environment = _environment(scratch, gitdir, worktree, cwd, overlay, extra_config)
        # The scratch index is a copy even when the working tree is the subject.
        # Its cached stat data is therefore stale in both layouts.  Refreshing
        # only when a view existed left `diff-index` calling clean files modified;
        # refreshing this owned copy is the one rule that fixes ordinary, nested,
        # and linked-worktree reads without touching the subject.
        #
        # A BARE SUBJECT HAS NO WORKING TREE TO REFRESH AGAINST, and asking Git
        # to do it there is not a stale-stat problem but a category error: Git
        # reports a real failure, which this build correctly treats as a refusal,
        # and an ordinary history read of a bare repository refused. The rule is
        # about aligning an index with the tree it describes, so where there is
        # no tree there is nothing to align.
        if worktree is not None:
            _refresh_constructed_index(subject, gitdir, environment, cwd, timeout)
        _confirm_head(subject, gitdir, environment, cwd, head, reproducible, timeout)
        return SterileRead(scratch=scratch, gitdir=gitdir, worktree=worktree, cwd=cwd,
                           environment=environment, head=head, scope=scope)
    except (GitRefusal, IntegrityError):
        scope.close_leaving_residue()
        raise
    except (KeyboardInterrupt, SystemExit):
        scope.close_leaving_residue()
        raise
    except BaseException as exc:
        # EVERY WAY THIS CONSTRUCTION CAN FAIL IS A REFUSAL, NOT A TRACEBACK.
        #
        # `errors.run_cli` catches `HxError` and `gitread.probe` catches
        # `GitRefusal`, so anything else escapes both and reaches the operator as
        # an unhandled traceback indistinguishable from a bug in the tool -- the
        # exact defect this pack recorded when three tools crashed identically.
        # It was repaired once for ONE spelling, a `subprocess.TimeoutExpired`
        # escaping the construction, and a second spelling then arrived: an
        # ordinary directory named `.Git` on a case-insensitive volume raised
        # `FileExistsError` out of the view builder. Repairing spellings does not
        # converge, so the CLASS is closed here instead.
        close_error = scope.close_leaving_residue()
        raise GitRefusal(
            "the sterile construction could not be completed, so this read is refused rather "
            "than performed against configuration the subject wrote",
            repository=str(subject), because=f"{type(exc).__name__}: {exc}",
            cleanup=None if close_error is None else str(close_error),
        ) from exc


def _is_bare(subject: Path) -> bool:
    subject = Path(subject).resolve()
    dot = subject / ".git"
    return (
        not os.path.lexists(dot)
        and (subject / "HEAD").is_file()
        and (subject / "objects").is_dir()
        and _declared_worktree(subject) is None
    )


def _declared_worktree(subject: Path) -> Path | None:
    """The worktree of a bare-shaped git directory that explicitly has one.

    A conventional bare repository is identified by its own ``HEAD`` and
    ``objects/`` entries.  Git also supports that shape as a git directory for
    a separate worktree: it declares both ``core.bare = false`` and
    ``core.worktree`` in the common configuration.  The latter is layout data,
    not a setting copied into the constructed configuration; the harness uses
    it only to select the tree whose contents it mirrors.
    """
    subject = Path(subject).resolve()
    dot = subject / ".git"
    if os.path.lexists(dot) or not (subject / "HEAD").is_file() or not (subject / "objects").is_dir():
        return None
    declared = config_as_data(subject / "config")
    bare = (declared.get("core.bare") or "").strip().lower()
    raw = (declared.get("core.worktree") or "").strip()
    if bare not in {"false", "no", "off", "0"} or not raw:
        return None
    path = Path(raw)
    return path if path.is_absolute() else (subject / path).resolve()


def _refresh_constructed_index(subject: Path, gitdir: Path, environment: dict, cwd: Path,
                               timeout: float) -> None:
    """Match the copied index's stat cache to the constructed working tree.

    A copied file necessarily has a new ctime.  The copied index still names the
    source ctime, so Git can report a clean file as modified before it compares
    contents; paths below a nested repository are especially affected because
    Git will not descend to establish equality.  Refresh only the scratch index
    after the complete view exists.  Nothing in this invocation addresses the
    subject's git directory, index, or working tree.
    """
    try:
        refreshed = instrument.launch(
            (resolve_git_binary(environment).path, "update-index", "--refresh"),
            radius=BLAST_RADIUS, cwd=str(cwd),
            env=environment, capture_output=True, text=True, check=False, timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise GitRefusal(
            "the constructed index timed out being refreshed against its constructed working "
            "tree, so this read is refused rather than answered",
            repository=str(subject), timeout=timeout,
        ) from exc
    except OSError as exc:
        raise GitRefusal(
            "the constructed index could not be refreshed against its constructed working tree",
            repository=str(subject), git_directory=str(gitdir), error=str(exc),
        ) from exc
    # `update-index --refresh` EXITS NON-ZERO WHEN ENTRIES DIFFER, and that is
    # information rather than failure: it is how Git says "these paths need
    # updating", which is the ordinary state of any repository with a modified
    # file. A first version treated the exit status as a refusal, and because
    # this refresh now runs for every constructed read, **every governed read of
    # an ordinary dirty repository refused** — 39 suite failures, including the
    # pin's own machinery, from one over-refusal.
    #
    # `fail-closed is the correct polarity and it is not a licence to
    # over-refuse` is already this record's own conclusion from the split-index
    # repair. So a real failure is distinguished from a report: Git writes
    # `fatal:` or `error:` to stderr when it could not do the work, and says
    # nothing there when it merely has paths to report.
    #
    # Failing to align the stat cache is not a correctness problem either way.
    # Git still compares content when the stat data disagrees, so an unrefreshed
    # index costs a comparison, never an answer.
    trouble = (refreshed.stderr or "")
    if refreshed.returncode != 0 and ("fatal:" in trouble or "error:" in trouble):
        raise GitRefusal(
            "the constructed index could not be refreshed against its constructed working tree",
            repository=str(subject), git_directory=str(gitdir), returncode=refreshed.returncode,
            stderr=trouble, stdout=refreshed.stdout or "",
        )


def _confirm_head(subject: Path, gitdir: Path, environment: dict, cwd: Path,
                  head: str | None, reproducible: bool, timeout: float) -> None:
    """The build must reproduce the subject, or refuse to answer about it.

    Without this a `reftable` subject — a ref store this build does not import —
    reported every tracked file as newly ADDED, at exit 0. That is the worst
    failure available to a read: not a refusal, an answer.
    """
    try:
        probe = instrument.launch(
            (resolve_git_binary(environment).path, "rev-parse", "HEAD"),
            radius=BLAST_RADIUS, cwd=str(cwd), env=environment,
            capture_output=True, text=True, check=False, timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        # A REFUSAL NAMES ITS CAUSE, and this one escaped as `TimeoutExpired`
        # from inside the construction — neither of this pack's refusals, and not
        # recognisable as one by any caller. Caught by the deadline tests that
        # already existed, which is the only reason it is a footnote.
        raise GitRefusal(
            "the constructed git directory timed out being confirmed against the subject, so "
            "this read is refused rather than answered. The deadline is the caller's own and "
            "this refusal names it, because an impatient caller that is handed a finding about "
            "the repository instead has been told the wrong thing",
            repository=str(subject), timeout=timeout,
        ) from exc
    except OSError as exc:
        raise GitRefusal(
            "the constructed git directory could not be confirmed against the subject",
            repository=str(subject), error=str(exc),
        ) from exc
    reproduced = probe.stdout.strip() if probe.returncode == 0 else None
    if not reproducible:
        # TWO UNKNOWNS COMPARING EQUAL IS NOT AGREEMENT. Without this a `reftable`
        # subject — whose refs this build does not copy — reported every tracked
        # file as newly ADDED, at exit 0. The check is on whether the store could
        # be reproduced at all, NOT on whether both sides happened to resolve
        # nothing: an ordinary repository whose HEAD names a branch nobody created
        # resolves nothing on both sides and is reproduced perfectly.
        raise GitRefusal(
            "this repository keeps its refs in a store this build does not import, so the "
            "constructed git directory cannot be shown to reproduce it and its HEAD is not "
            "evidence of anything. Refused rather than answered",
            repository=str(subject), git_directory=str(gitdir),
        )
    if head != reproduced:
        raise GitRefusal(
            "the constructed git directory does not reproduce the subject's HEAD, so a governed "
            "read of it would be an answer about a different repository",
            repository=str(subject), subject_head=head or "unresolved",
            reproduced=reproduced or "unresolved",
        )
