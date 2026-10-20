"""workspace_report: four buckets, and the unknown one that blocks."""

import subprocess

import gitread
import pytest

import workspace_report


def _git(repo, *args):
    subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, check=True)


@pytest.fixture
def repo(tmp_path):
    directory = tmp_path / "throwaway"
    directory.mkdir()
    _git(directory, "init", "--quiet", "--initial-branch", "main")
    _git(directory, "config", "user.name", "Throwaway Tester")
    _git(directory, "config", "user.email", "tester@example.invalid")
    _git(directory, "config", "commit.gpgsign", "false")
    (directory / "tracked.txt").write_text("committed content\n")
    _git(directory, "add", "tracked.txt")
    _git(directory, "commit", "--quiet", "-m", "first commit")
    return directory


def test_tracked_committed_file_is_tracked_product(repo):
    report = workspace_report.classify_workspace(repo)
    assert "tracked.txt" in report.tracked_product
    assert report.clean


def test_unclassified_untracked_file_is_unknown_and_blocks(repo):
    (repo / "mystery.tmp").write_text("nobody said anything about this\n")
    report = workspace_report.classify_workspace(repo)
    assert "mystery.tmp" in report.unknown
    assert report.clean is False
    assert "unclassified: mystery.tmp" in report.render()


def test_untracked_file_matching_ignored_private_pattern_is_ignored_private(repo):
    (repo / "secret.local").write_text("private scratch data\n")
    report = workspace_report.classify_workspace(repo, ignored_private=("*.local",))
    assert "secret.local" in report.ignored_private
    assert "secret.local" not in report.unknown
    assert report.clean


def test_untracked_file_matching_safe_generated_pattern_is_safe_generated(repo):
    (repo / "build.out").write_text("regeneratable\n")
    report = workspace_report.classify_workspace(repo, safe_generated=("*.out",))
    assert "build.out" in report.safe_generated
    assert "build.out" not in report.unknown
    assert report.clean


def test_staged_but_uncommitted_file_is_not_tracked_product(repo):
    (repo / "staged.txt").write_text("about to be committed\n")
    _git(repo, "add", "staged.txt")
    report = workspace_report.classify_workspace(repo)
    # Pending, undeclared, so it is unknown rather than silently treated as
    # already-committed tracked product.
    assert "staged.txt" in report.unknown
    assert "staged.txt" not in report.tracked_product
    assert report.clean is False


def test_whitespace_damage_blocks_even_with_no_unknown_files(repo):
    (repo / "tracked.txt").write_text("committed content   \n")
    _git(repo, "add", "tracked.txt")
    report = workspace_report.classify_workspace(repo)
    assert report.unknown == []
    assert report.whitespace_damage != ""
    assert report.clean is False


def test_report_never_deletes_or_mutates_the_workspace(repo):
    (repo / "mystery.tmp").write_text("still here after reporting\n")
    workspace_report.classify_workspace(repo)
    assert (repo / "mystery.tmp").exists()
    assert (repo / "mystery.tmp").read_text() == "still here after reporting\n"


# --- D15: an undeclared exit status is not the documented negative -------------
#
# `_ignore_rule` was the third call site D15 names, and the only one no test
# pinned — an independent audit mutated the `failed` branch away and the whole
# suite still passed. Exit 1 means "not ignored"; anything else means git ran
# and could not answer, and returning the negative's sentence for it states, as
# a fact, that no ignore rule covers the path.


def test_an_unanswerable_ignore_question_is_unknown_not_no_rule(tmp_path):
    import subprocess

    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", "."], cwd=root, check=True)

    # A path that escapes the repository: git exits 128, not 1.
    answer = workspace_report._ignore_rule(str(root), "../escapes")
    assert answer.startswith("unknown")
    assert "no ignore rule" not in answer


def test_an_ordinary_not_ignored_path_still_says_so(tmp_path):
    import subprocess

    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", "."], cwd=root, check=True)
    (root / ".git" / "info" / "exclude").write_text("")

    assert "no ignore rule" in workspace_report._ignore_rule(str(root), "ordinary.txt")


# --- A staged private addition is not an ignored artifact ----
#
# A path classified `*.local` and then staged with `git add -f` used to land in
# `ignored_private` and read as clean — "1 tracked, 1 ignored, 0 generated" —
# while it sat in the index waiting to become the next commit's contents. That
# is the inbox's EC-001 accident wearing this module's own declaration as a
# disguise. Below, the owner's Git is replaced at the one boundary every read
# crosses (`gitread._run`), because the Core Git read barrier cannot run inside
# this worker sandbox; the classification itself — the staged-addition split,
# the bucket order, the pattern semantics, the NUL path decoding, the render,
# the CLI verdict — is the shipped code, not a reimplementation of it. The
# real-Git cases that follow this block still own the end-to-end truth.


class _GitReads:
    """The owner's side of the reads classification makes, as fixture state.

    ``committed`` is HEAD, ``staged`` the additions the index holds beyond it,
    ``others`` the untracked listing, ``renames`` the (source, destination)
    pairs the index holds as moves of committed paths. `--cached` answers with
    committed ∪ staged ∪ every rename destination, because that is what an
    index is: `ls-files` lists what the index holds and never detects a rename.

    The staged-addition read is the one place rename detection is real, so the
    fixture models Git's two behaviors exactly. Asked without `--no-renames`,
    a detected pair is ONE record under status R and `--diff-filter=A` drops
    it — the staged destination goes unreported.
    Asked with it, the pair is a D and an A and the destination is an addition
    like any other. A fixture that answered destinations either way would make
    the rename tests below pass with the fix reverted, pretending the
    destination into the pending set; `test_the_seam_distinguishes...` pins
    this model so that cannot happen silently.

    Every staged-addition query the shipped code made is kept in ``queries``,
    so a test can hold the flags themselves to account. Nothing here invokes
    Git, which is the point: the seam is the boundary, not the logic behind it.
    """

    def __init__(self, *, committed=(), staged=(), others=(), renames=()):
        self.committed = tuple(committed)
        self.staged = tuple(staged)
        self.others = tuple(others)
        self.renames = tuple(renames)
        self.queries: list[tuple[str, ...]] = []

    def install(self, monkeypatch):
        reads = self

        def run(repository, *arguments, timeout=30.0, text=True, input_value=None,
                env_overlay=None, allow_transports=()):
            verb, *rest = arguments
            if verb == "ls-files":
                assert "--cached" in rest or "--others" in rest, arguments
                in_index = {
                    *reads.committed, *reads.staged,
                    *{destination for _source, destination in reads.renames},
                }
                wanted = in_index if "--cached" in rest else set(reads.others)
                assert text is False, "every path enumeration in this module is -z"
                return b"".join(
                    path.encode("utf-8", "surrogateescape") + b"\x00" for path in sorted(wanted)
                )
            if verb == "diff" and "--diff-filter=A" in rest:
                reads.queries.append(tuple(arguments))
                additions = set(reads.staged)
                if "--no-renames" in rest:
                    additions.update(
                        destination for _source, destination in reads.renames
                    )
                return "".join(path + "\x00" for path in sorted(additions))
            if verb == "diff" and "--check" in rest:
                return ""          # no whitespace damage in these fixtures
            raise AssertionError(
                f"classification made a read this fixture does not model: {arguments}"
            )

        monkeypatch.setattr(gitread, "_run", run)
        return self


def test_a_staged_private_addition_blocks_closure_with_its_declaration(monkeypatch, tmp_path):
    """A staged private addition is reported on the baseline fixture shape.

    The exact state the native baseline measured — `synthetic.local`, newly
    added to the index, classified by `*.local` — must not read as clean with
    the file counted as one ignored artifact.
    """
    _GitReads(committed=("tracked.txt",), staged=("synthetic.local",)).install(monkeypatch)
    report = workspace_report.classify_workspace(
        tmp_path / "repo", ignored_private=("*.local",)
    )
    assert [(f.path, f.pattern) for f in report.staged_private] == [
        ("synthetic.local", "*.local")
    ]
    assert report.ignored_private == []
    assert report.unknown == []
    assert report.tracked_product == ["tracked.txt"]
    assert report.clean is False
    rendered = report.render()
    assert "staged private addition: synthetic.local" in rendered
    assert "classified private by: *.local" in rendered


def test_an_untracked_private_artifact_is_still_ignored_private_and_clean(monkeypatch, tmp_path):
    """The legitimate half of the rule, preserved: untracked private stays put."""
    _GitReads(committed=("tracked.txt",), others=("scratch.local",)).install(monkeypatch)
    report = workspace_report.classify_workspace(
        tmp_path / "repo", ignored_private=("*.local",)
    )
    assert report.staged_private == []
    assert report.ignored_private == ["scratch.local"]
    assert report.clean
    assert report.render() == "workspace: 1 tracked, 1 ignored, 0 generated"


def test_a_staged_undeclared_path_is_still_unknown_and_blocks(monkeypatch, tmp_path):
    """Staging an ordinary file nobody classified is unaffected: unknown."""
    _GitReads(committed=("tracked.txt",), staged=("notes.txt",)).install(monkeypatch)
    report = workspace_report.classify_workspace(tmp_path / "repo")
    assert report.staged_private == []
    assert report.unknown == ["notes.txt"]
    assert "unclassified: notes.txt" in report.render()
    assert report.clean is False


def test_a_staged_generated_path_no_private_declaration_covers_stays_clean(monkeypatch, tmp_path):
    """The finding scopes itself to private additions; generated is not widened."""
    _GitReads(committed=("tracked.txt",), staged=("build/report.out",)).install(monkeypatch)
    report = workspace_report.classify_workspace(
        tmp_path / "repo", safe_generated=("build/",)
    )
    assert report.safe_generated == ["build/report.out"]
    assert report.staged_private == []
    assert report.unknown == []
    assert report.clean


def test_an_untracked_generated_path_is_safe_generated_and_clean(monkeypatch, tmp_path):
    _GitReads(committed=("tracked.txt",), others=("dist/app.out",)).install(monkeypatch)
    report = workspace_report.classify_workspace(
        tmp_path / "repo", safe_generated=("dist/",)
    )
    assert report.safe_generated == ["dist/app.out"]
    assert report.staged_private == []
    assert report.clean


def test_a_staged_path_covered_by_private_and_generated_both_cannot_be_laundered(
    monkeypatch, tmp_path
):
    """The laundering route this finding is about.

    Bucket order decides. With the generated declaration asked first, a staged
    path covered by both reads as regenerable output and stays clean — the
    private classification washed out by a pattern that merely also matched.
    Private is asked first, so the path blocks with its private evidence.
    """
    _GitReads(committed=("tracked.txt",), staged=("cache/build.local.out",)).install(monkeypatch)
    report = workspace_report.classify_workspace(
        tmp_path / "repo", ignored_private=("*.local*",), safe_generated=("*.out",)
    )
    assert [f.path for f in report.staged_private] == ["cache/build.local.out"]
    assert report.safe_generated == []
    assert report.ignored_private == []
    assert report.clean is False
    assert "classified private by: *.local*" in report.render()


def test_an_untracked_path_covered_by_both_stays_private_and_clean(monkeypatch, tmp_path):
    """Same overlap, untracked: the private classification wins, and blocks nothing."""
    _GitReads(committed=("tracked.txt",), others=("cache/build.local.out",)).install(monkeypatch)
    report = workspace_report.classify_workspace(
        tmp_path / "repo", ignored_private=("*.local*",), safe_generated=("*.out",)
    )
    assert report.ignored_private == ["cache/build.local.out"]
    assert report.safe_generated == []
    assert report.staged_private == []
    assert report.clean


def test_a_staged_private_path_with_unicode_and_spaces_is_reported_verbatim(
    monkeypatch, tmp_path
):
    """The evidence line carries the real path, not one git would have C-quoted."""
    paths = ("session café/notes privé.local", "my notes/secrets.local")
    _GitReads(committed=("tracked.txt",), staged=paths).install(monkeypatch)
    report = workspace_report.classify_workspace(
        tmp_path / "repo", ignored_private=("*.local",)
    )
    assert [f.path for f in report.staged_private] == sorted(paths)
    rendered = report.render()
    for path in paths:
        assert f"staged private addition: {path}" in rendered
    assert "\\303" not in rendered, "a quoted path escaped the report verbatim"
    assert '"my notes' not in rendered


def test_the_reported_declaration_is_the_deciding_one_not_an_overridden_negation(
    monkeypatch, tmp_path
):
    """Evidence names the rule that classified, never a negation that lost."""
    _GitReads(committed=("tracked.txt",), staged=("synthetic.local",)).install(monkeypatch)
    report = workspace_report.classify_workspace(
        tmp_path / "repo",
        ignored_private=("*.local", "!synthetic.local", "synthetic.local"),
    )
    assert [(f.path, f.pattern) for f in report.staged_private] == [
        ("synthetic.local", "synthetic.local")
    ]


def test_a_directory_declaration_names_itself_as_the_evidence(monkeypatch, tmp_path):
    """A path covered via its directory is reported with the directory's rule."""
    _GitReads(committed=("tracked.txt",), staged=("secrets/agent.local",)).install(monkeypatch)
    report = workspace_report.classify_workspace(
        tmp_path / "repo", ignored_private=("secrets/",)
    )
    assert [(f.path, f.pattern) for f in report.staged_private] == [
        ("secrets/agent.local", "secrets/")
    ]


def test_the_report_shape_grew_without_moving_existing_fields():
    """`staged_private` is additive: a caller building the old shape keeps it."""
    legacy = workspace_report.WorkspaceReport(
        ["a.txt"], ["b.local"], ["c.out"], ["d.tmp"], "damage"
    )
    assert legacy.staged_private == []
    assert legacy.clean is False
    assert workspace_report.WorkspaceReport().staged_private == []


def test_the_cli_exits_nonzero_and_prints_the_staged_private_evidence(
    monkeypatch, tmp_path, capsys
):
    _GitReads(committed=("tracked.txt",), staged=("synthetic.local",)).install(monkeypatch)
    status = workspace_report._cli([str(tmp_path / "repo"), "--ignore-private", "*.local"])
    captured = capsys.readouterr()
    assert status == 1
    assert "workspace is not in a closable state" in captured.out
    assert "staged private addition: synthetic.local" in captured.out
    assert "classified private by: *.local" in captured.out


def test_the_cli_still_exits_zero_for_an_untracked_private_artifact(
    monkeypatch, tmp_path, capsys
):
    _GitReads(committed=("tracked.txt",), others=("scratch.local",)).install(monkeypatch)
    status = workspace_report._cli([str(tmp_path / "repo"), "--ignore-private", "*.local"])
    assert status == 0
    assert capsys.readouterr().out.strip() == "workspace: 1 tracked, 1 ignored, 0 generated"


# --- Destination rename detection must report staged private additions ----
#
# The native baseline: `git mv committedordinary.txt
# renamed.local`, actual `git diff --cached` status R100, `_staged_additions`
# [] and `classify_workspace(ignored_private=('*.local',))` reporting CLEAN
# with `tracked_product=['renamed.local']` — a private path staged for the
# next commit, read as already-committed product, because `--diff-filter=A`
# had been trusting rename detection to say what is new. A rename's
# destination is a path no commit has ever held; detection is a summary over
# the delete+add pair that hides exactly that fact. The owning read now passes
# `--no-renames`, and the tests below hold the seam to the real query
# semantics: the fixture answers detection on AND off the way Git does, so
# these pass only while the shipped read actually disables detection.


def test_the_staged_addition_read_turns_rename_detection_off(monkeypatch, tmp_path):
    """The flag is the fix, so the flags are what the query is held to.

    `--no-renames` is the one switch that makes a rename's destination visible
    to `--diff-filter=A`. The rest of the query is pinned too: HEAD..index,
    names only, NUL-separated, additions only, no external diff program the
    repository could name.
    """
    reads = _GitReads(committed=("tracked.txt",)).install(monkeypatch)
    assert workspace_report._staged_additions(tmp_path / "repo") == []
    assert reads.queries == [
        ("diff", "--no-ext-diff", "--no-renames", "--cached", "--name-only",
         "--diff-filter=A", "-z")
    ], "the staged-addition read changed shape"


def test_the_seam_distinguishes_detection_from_no_detection(monkeypatch, tmp_path):
    """Anti-vacuity for every rename test in this file.

    The fixture must answer the pre-fix query the way Git answered it in the
    baseline — one R record, dropped by `--diff-filter=A` — or the tests below
    would pass with `--no-renames` reverted, a destination quietly pretended
    into the pending set. Both behaviors are asked for here, one flag apart,
    against the same fixture state.
    """
    _GitReads(
        committed=("tracked.txt",),
        renames=(("committedordinary.txt", "renamed.local"),),
    ).install(monkeypatch)
    as_production_shipped_it = gitread._run(
        tmp_path / "repo", "diff", "--no-ext-diff", "--no-renames", "--cached",
        "--name-only", "--diff-filter=A", "-z",
    )
    as_the_baseline_asked_it = gitread._run(
        tmp_path / "repo", "diff", "--no-ext-diff", "--cached", "--name-only",
        "--diff-filter=A", "-z",
    )
    assert as_production_shipped_it == "renamed.local\x00"
    assert as_the_baseline_asked_it == "", "the fixture forgot that detection hides the destination"


def test_a_rename_destination_is_an_addition_once_detection_is_off(monkeypatch, tmp_path):
    """The owning read's answer for the baseline's exact index state."""
    _GitReads(
        committed=("tracked.txt",),
        renames=(("committedordinary.txt", "renamed.local"),),
    ).install(monkeypatch)
    assert workspace_report._staged_additions(tmp_path / "repo") == ["renamed.local"]


def test_a_renamed_private_destination_blocks_not_read_as_tracked_product(
    monkeypatch, tmp_path
):
    """A private destination staged by a move must be reported: `renamed.local`
    from a committed ordinary file is a private addition on its way into history, not
    one more piece of committed product — which is the clean report the native
    baseline measured."""
    _GitReads(
        committed=("tracked.txt",),
        renames=(("committedordinary.txt", "renamed.local"),),
    ).install(monkeypatch)
    report = workspace_report.classify_workspace(
        tmp_path / "repo", ignored_private=("*.local",)
    )
    assert [(f.path, f.pattern) for f in report.staged_private] == [
        ("renamed.local", "*.local")
    ]
    assert report.tracked_product == ["tracked.txt"]
    assert report.ignored_private == []
    assert report.unknown == []
    assert report.clean is False
    rendered = report.render()
    assert "staged private addition: renamed.local" in rendered
    assert "classified private by: *.local" in rendered


def test_a_renamed_destination_nobody_declared_is_unknown_and_blocks(monkeypatch, tmp_path):
    """The finding does not narrow to private: a renamed-in path with no
    declaration at all is still an unclassified pending addition."""
    _GitReads(
        committed=("tracked.txt",),
        renames=(("committedordinary.txt", "moved.txt"),),
    ).install(monkeypatch)
    report = workspace_report.classify_workspace(tmp_path / "repo")
    assert report.staged_private == []
    assert report.unknown == ["moved.txt"]
    assert report.tracked_product == ["tracked.txt"]
    assert report.clean is False


def test_a_renamed_generated_destination_stays_generated_and_clean(monkeypatch, tmp_path):
    """Scope: a renamed destination the project declared regenerable is not
    smuggled into the private finding."""
    _GitReads(
        committed=("tracked.txt",),
        renames=(("build/old.out", "build/regenerated.out"),),
    ).install(monkeypatch)
    report = workspace_report.classify_workspace(
        tmp_path / "repo", safe_generated=("build/",)
    )
    assert report.safe_generated == ["build/regenerated.out"]
    assert report.staged_private == []
    assert report.unknown == []
    assert report.clean


def test_the_deleted_source_of_a_rename_is_not_itself_a_finding(monkeypatch, tmp_path):
    """No scope creep: the move's source is in HEAD and gone from the index —
    a deletion, which is not this report's question, and it must not surface
    in any bucket."""
    _GitReads(
        committed=("tracked.txt",),
        renames=(("committedordinary.txt", "renamed.local"),),
    ).install(monkeypatch)
    report = workspace_report.classify_workspace(
        tmp_path / "repo", ignored_private=("*.local",)
    )
    everywhere = {
        *report.tracked_product, *report.ignored_private, *report.safe_generated,
        *report.unknown, *[finding.path for finding in report.staged_private],
    }
    assert "committedordinary.txt" not in everywhere


# --- Staged private additions against real Git ----------------------------------------
#
# These need a real repository, so they need the Core Git read barrier and
# cannot be executed inside the worker OS sandbox. They are UNVERIFIED here
# and are the coordinator's fixtures to run. The rename block at the end is
# It reproduces the native baseline (`git mv` of a committed
# ordinary file to a private destination, actual status R100) and the paths
# either side of it, so `--no-renames` is judged by Git rather than by this
# file's own model of it.


def test_a_staged_private_addition_blocks_closure(repo):
    """The criterion against real Git: `git add -f` is how the baseline
    measured the defect, and it is how the accident happens."""
    (repo / "synthetic.local").write_text("private scratch data\n")
    _git(repo, "add", "--force", "synthetic.local")
    report = workspace_report.classify_workspace(repo, ignored_private=("*.local",))
    assert [(f.path, f.pattern) for f in report.staged_private] == [
        ("synthetic.local", "*.local")
    ]
    assert report.ignored_private == []
    assert report.unknown == []
    assert report.clean is False
    assert "staged private addition: synthetic.local" in report.render()
    assert "classified private by: *.local" in report.render()
    # Read-only semantics: reporting left the file and the index alone.
    assert (repo / "synthetic.local").read_text() == "private scratch data\n"


def test_a_staged_path_matching_private_and_generated_both_blocks(repo):
    (repo / "cache.local.out").write_text("both declarations cover this\n")
    _git(repo, "add", "--force", "cache.local.out")
    report = workspace_report.classify_workspace(
        repo, ignored_private=("*.local*",), safe_generated=("*.out",)
    )
    assert [f.path for f in report.staged_private] == ["cache.local.out"]
    assert report.safe_generated == []
    assert report.clean is False


def test_a_committed_private_path_is_not_reclassified(repo):
    """Ordinary committed history keeps its meaning: the finding judges NEW
    additions, and reclassifying all historical tracked data was expressly
    not asked for."""
    (repo / "legacy.local").write_text("committed long ago\n")
    _git(repo, "add", "legacy.local")
    _git(repo, "commit", "--quiet", "-m", "legacy private data")
    report = workspace_report.classify_workspace(repo, ignored_private=("*.local",))
    assert report.tracked_product == ["legacy.local", "tracked.txt"]
    assert report.staged_private == []
    assert report.ignored_private == []
    assert report.clean


def test_real_git_confirms_the_flag_is_what_exposes_the_destination(repo):
    """Ask Git whether the staged move hides the destination: one index
    state, one flag apart. Without `--no-renames` the pair is a single R100
    record and `--diff-filter=A` sees nothing; with it the pair is D + A and
    the destination is named."""
    (repo / "committedordinary.txt").write_text("committed content\n")
    _git(repo, "add", "committedordinary.txt")
    _git(repo, "commit", "--quiet", "-m", "an ordinary committed file")
    _git(repo, "mv", "committedordinary.txt", "renamed.local")

    def additions(*extra):
        result = subprocess.run(
            ["git", "diff", "--cached", "--name-only", "--diff-filter=A", "-z", *extra],
            cwd=str(repo), capture_output=True, text=True, check=True,
        )
        return [path for path in result.stdout.split("\x00") if path]

    assert additions() == []
    assert additions("--no-renames") == ["renamed.local"]


def test_a_renamed_committed_file_to_a_private_destination_blocks_closure(repo):
    """The native baseline itself, as the fix's acceptance: `git mv
    committedordinary.txt renamed.local` — actual status R100, and previously
    a CLEAN report counting `renamed.local` as tracked product with
    `staged_private` empty."""
    (repo / "committedordinary.txt").write_text("committed content\n")
    _git(repo, "add", "committedordinary.txt")
    _git(repo, "commit", "--quiet", "-m", "an ordinary committed file")
    _git(repo, "mv", "committedordinary.txt", "renamed.local")
    index_before = (repo / ".git" / "index").read_bytes()

    report = workspace_report.classify_workspace(repo, ignored_private=("*.local",))

    assert [(f.path, f.pattern) for f in report.staged_private] == [
        ("renamed.local", "*.local")
    ]
    assert report.tracked_product == ["tracked.txt"]
    assert report.ignored_private == []
    assert report.unknown == []
    assert report.clean is False
    assert "staged private addition: renamed.local" in report.render()
    assert "classified private by: *.local" in report.render()
    # Read-only semantics: the move is the owner's, not this tool's.
    assert (repo / "renamed.local").read_text() == "committed content\n"
    assert not (repo / "committedordinary.txt").exists()
    assert (repo / ".git" / "index").read_bytes() == index_before


def test_rename_detection_without_mv_still_cannot_hide_the_destination(repo):
    """`git mv` is only metadata; detection pairs on content. With the source
    removed and identical bytes staged under a private name, `git diff
    --cached` answers R100 all the same — so the fix must not depend on how
    the pair got into the index."""
    (repo / "committedordinary.txt").write_text("committed content\n")
    _git(repo, "add", "committedordinary.txt")
    _git(repo, "commit", "--quiet", "-m", "an ordinary committed file")
    _git(repo, "rm", "-q", "committedordinary.txt")
    (repo / "secret.local").write_text("committed content\n")
    _git(repo, "add", "secret.local")
    report = workspace_report.classify_workspace(repo, ignored_private=("*.local",))
    assert [(f.path, f.pattern) for f in report.staged_private] == [
        ("secret.local", "*.local")
    ]
    assert report.tracked_product == ["tracked.txt"]
    assert report.clean is False


def test_a_committed_file_staged_with_an_ordinary_modification_stays_tracked(repo):
    """`--no-renames` widened the pending set by exactly the rename
    destinations. A committed file staged with a modification is an M record,
    stays tracked product, and reports clean."""
    (repo / "tracked.txt").write_text("committed content, revised\n")
    _git(repo, "add", "tracked.txt")
    report = workspace_report.classify_workspace(repo, ignored_private=("*.local",))
    assert report.tracked_product == ["tracked.txt"]
    assert report.staged_private == []
    assert report.unknown == []
    assert report.clean


def test_a_new_destination_whose_source_remains_is_a_plain_addition(repo):
    """A copy-shaped destination: the committed source stays, so there is no
    deletion to pair with and the destination was an A record all along. The
    fix must not have disturbed that route."""
    (repo / "committedordinary.txt").write_text("committed content\n")
    _git(repo, "add", "committedordinary.txt")
    _git(repo, "commit", "--quiet", "-m", "an ordinary committed file")
    (repo / "duplicate.local").write_text("committed content\n")
    _git(repo, "add", "--force", "duplicate.local")
    report = workspace_report.classify_workspace(repo, ignored_private=("*.local",))
    assert [f.path for f in report.staged_private] == ["duplicate.local"]
    assert report.tracked_product == ["committedordinary.txt", "tracked.txt"]
    assert report.clean is False


def test_a_rename_destination_with_a_unicode_space_name_is_reported_verbatim(repo):
    """The evidence carries the real destination path, not one Git would have
    C-quoted without `-z`."""
    (repo / "committed ordinary.txt").write_text("committed content\n")
    _git(repo, "add", "committed ordinary.txt")
    _git(repo, "commit", "--quiet", "-m", "an ordinary committed file")
    _git(repo, "mv", "committed ordinary.txt", "renamed café notes.local")
    report = workspace_report.classify_workspace(repo, ignored_private=("*.local",))
    assert [f.path for f in report.staged_private] == ["renamed café notes.local"]
    rendered = report.render()
    assert "staged private addition: renamed café notes.local" in rendered
    assert "\\303" not in rendered, "a quoted path escaped the report verbatim"
    assert report.clean is False
