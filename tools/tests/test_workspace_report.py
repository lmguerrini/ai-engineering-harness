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
    ``others`` the untracked listing. `--cached` answers with committed ∪
    staged because that is what an index is. Nothing here invokes Git, which
    is the point: the seam is the boundary, not the logic behind it.
    """

    def __init__(self, *, committed=(), staged=(), others=()):
        self.committed = tuple(committed)
        self.staged = tuple(staged)
        self.others = tuple(others)

    def install(self, monkeypatch):
        reads = self

        def run(repository, *arguments, timeout=30.0, text=True, input_value=None,
                env_overlay=None, allow_transports=()):
            verb, *rest = arguments
            if verb == "ls-files":
                assert "--cached" in rest or "--others" in rest, arguments
                wanted = {*reads.committed, *reads.staged} if "--cached" in rest else set(reads.others)
                assert text is False, "every path enumeration in this module is -z"
                return b"".join(
                    path.encode("utf-8", "surrogateescape") + b"\x00" for path in sorted(wanted)
                )
            if verb == "diff" and "--diff-filter=A" in rest:
                return "".join(path + "\x00" for path in sorted(reads.staged))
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


# --- Staged private additions against real Git ----------------------------------------
#
# These need a real repository, so they need the Core Git read barrier and
# cannot be executed inside the worker OS sandbox. They are UNVERIFIED here
# and are the coordinator's fixtures to run.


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
