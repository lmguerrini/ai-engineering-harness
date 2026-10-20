"""The acceptance criteria the Pilot Run's candidates named, as executable tests.

Each test here is the criterion from one evolution candidate, written so that
removing the change makes it fail. They are grouped because they are one defect
class seen four times: a rule set that is not what the report implies it is.
"""

import json
import subprocess

import pytest

import outgoing_scan
from commit_gate import TermSet, validate_message
from project_contract import ProjectContract


def _git(repo, *args):
    subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, check=True)


def _head(repo):
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=str(repo), capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    directory = tmp_path / "project"
    directory.mkdir()
    _git(directory, "init", "--quiet", "--initial-branch", "main")
    _git(directory, "config", "user.name", "Ordinary Human")
    _git(directory, "config", "user.email", "human@example.invalid")
    _git(directory, "config", "commit.gpgsign", "false")
    return directory


@pytest.fixture
def pack_defaults(tmp_path):
    """The shipped default vocabulary, as the tiering change leaves it."""
    pack = tmp_path / "pack"
    (pack / "policy").mkdir(parents=True)
    source = __import__("pathlib").Path(__file__).resolve().parent.parent.parent
    (pack / "policy" / "private-terms.default.json").write_text(
        (source / "policy" / "private-terms.default.json").read_text()
    )
    return pack


def _contract(tmp_path, repo, body=""):
    path = tmp_path / "PROJECT.yaml"
    path.write_text(f"project:\n  repo_path: {repo}\n{body}")
    return path


# --- EC-P: one --project invocation reproduces the runner script's verdict ----

def test_the_project_flag_alone_reproduces_a_scan(repo, tmp_path, pack_defaults, capsys):
    """EC-P's criterion: only `--project`, and the same answer.

    With the contract supplying the repository, the positionals are
    [REF] [BASELINE]. Getting that wrong bound the ref to `repository` and then
    refused for want of a ref — the contract was supplying the repo path while
    the command line was still read as though it were not.
    """
    (repo / "a.txt").write_text("ordinary content\n")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "--quiet", "-m", "first")

    contract = tmp_path / "PROJECT.yaml"
    contract.write_text(
        f"project:\n  repo_path: {repo}\n"
        f"private_terms:\n  default_set: {pack_defaults / 'policy' / 'private-terms.default.json'}\n"
    )

    assert outgoing_scan._cli(["--project", str(contract), "main"]) == 0
    out = capsys.readouterr().out
    assert "outgoing range ROOT..main [tiered]: clean" in out
    # The rule the scan ran is named, with how it was reached and its digest, so
    # a surprising count can be attributed to the tree or to the checker. This
    # contract names one absolute location, so the answer is `declared`: nothing
    # was substituted for anything, which is a different fact from `canonical`
    # and is reported as one.
    assert "rules read from:" in out and "(declared, sha256 " in out
    assert "rules applied:" in out


def test_an_unreadable_contract_exits_distinctly_rather_than_scanning_nothing(tmp_path, capsys):
    """Exit 2, not 0. A gate that could not read its rules has not passed."""
    bad = tmp_path / "PROJECT.yaml"
    bad.write_text("project:\n  name: a\n   bad_indent: b\n")
    assert outgoing_scan._cli(["--project", str(bad), "main"]) == 2
    assert "CONTRACT UNREADABLE" in capsys.readouterr().out


# --- EC-M: bare common words must not fire on blob content -------------------

def test_ordinary_prose_containing_a_worker_name_scans_clean_in_a_data_file(repo, tmp_path, pack_defaults):
    """EC-M's criterion, verbatim.

    `claude` matched Jean-Claude Martin in committed prose and `terra` is
    Italian for "ground". Four such findings, zero true positives, and clearing
    one cost a full history rebuild.
    """
    (repo / "corpus.txt").write_text(
        "Jean-Claude Martin spoke about the envelope of the agreement.\n"
        "Il satellite fu lasciato a terra.\n"
    )
    _git(repo, "add", "corpus.txt")
    _git(repo, "commit", "--quiet", "-m", "add source material")

    contract = ProjectContract.load(_contract(tmp_path, repo), pack_root=pack_defaults)
    scanner = outgoing_scan.Scanner(
        TermSet.of(
            contract.default_terms, contract.default_patterns,
            contract.default_identity_terms, contract.default_identity_patterns,
        )
    )
    report = outgoing_scan.scan_outgoing(repo, ref=_head(repo), baseline=None, scanner=scanner)
    assert report.clean, report.render()


def test_the_same_worker_name_in_a_commit_message_is_still_refused(repo, tmp_path, pack_defaults):
    """The other half of EC-M. Narrowing the tier must not disarm the real case."""
    contract = ProjectContract.load(_contract(tmp_path, repo), pack_root=pack_defaults)
    term_set = TermSet.of(
        contract.default_terms, contract.default_patterns,
        contract.default_identity_terms, contract.default_identity_patterns,
    )
    violations = validate_message(
        "Add the loader\n\n- Route the work to claude for review\n- Record the outcome\n",
        term_set,
    )
    assert any(v.rule == "PRIVATE_TERM" for v in violations), violations


def test_a_branch_name_carrying_a_worker_name_is_still_refused(repo, tmp_path, pack_defaults):
    """Ref names are written deliberately, so they keep the full vocabulary."""
    (repo / "a.txt").write_text("x\n")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "--quiet", "-m", "first")
    contract = ProjectContract.load(_contract(tmp_path, repo), pack_root=pack_defaults)
    scanner = outgoing_scan.Scanner(
        TermSet.of(
            contract.default_terms, contract.default_patterns,
            contract.default_identity_terms, contract.default_identity_patterns,
        )
    )
    leaks = scanner.scan_name("feature/spark-review", location="ref_name", subject="ref")
    assert any(leak.kind == "private_term" for leak in leaks), leaks


# --- EC-I: the ticket pattern must not fire on an ordinary Python project ----

def test_a_lockfile_and_a_sha256_reference_scan_clean_with_no_exemption(repo, tmp_path, pack_defaults):
    """EC-I's criterion, verbatim. Measured at 7 findings, 0 true positives."""
    (repo / "uv.lock").write_text("blis-1.2.0\ncffi-2.0.0\nidna-3.10\n")
    (repo / "notes.md").write_text("Encoded as utf-8 and hashed with SHA-256 for post-2011 records.\n")
    _git(repo, "add", "uv.lock", "notes.md")
    _git(repo, "commit", "--quiet", "-m", "add dependency lock")

    contract = ProjectContract.load(_contract(tmp_path, repo), pack_root=pack_defaults)
    scanner = outgoing_scan.Scanner(
        TermSet.of(
            contract.default_terms, contract.default_patterns,
            contract.default_identity_terms, contract.default_identity_patterns,
        )
    )
    report = outgoing_scan.scan_outgoing(repo, ref=_head(repo), baseline=None, scanner=scanner)
    assert report.clean, report.render()


# --- EC-H: the defaults must apply, and the report must say what it applied ---

def test_the_two_invocations_that_disagreed_now_agree(repo, tmp_path, pack_defaults):
    """EC-H's criterion.

    The same scanner over the same range reported `clean (5 commits, 17 blobs)`
    with project terms only and `7 leak(s)` with defaults plus project terms.
    Nothing in the first report disclosed that 59 rules were absent.
    """
    (repo / "doc.md").write_text("The runtime pack governs this work.\n")
    _git(repo, "add", "doc.md")
    _git(repo, "commit", "--quiet", "-m", "add a document")
    head = _head(repo)

    contract = ProjectContract.load(
        _contract(tmp_path, repo, "private_terms:\n  project_additions: [\"projectword\"]\n"),
        pack_root=pack_defaults,
    )
    # What the coordinator types: only the project's own additions.
    with_project_terms = TermSet.of(
        (*contract.default_terms, *contract.project_terms),
        (*contract.default_patterns, *contract.project_patterns),
        contract.default_identity_terms,
        contract.default_identity_patterns,
    )
    report = outgoing_scan.scan_outgoing(
        repo, ref=head, baseline=None, scanner=outgoing_scan.Scanner(with_project_terms)
    )
    assert not report.clean, "the default vocabulary was not applied"
    assert any("private term" in leak.detail for leak in report.leaks)


def test_every_report_states_the_rule_counts_it_applied(repo, tmp_path, pack_defaults):
    """A report that does not say what it loaded cannot be audited."""
    (repo / "a.txt").write_text("ordinary\n")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "--quiet", "-m", "first")
    contract = ProjectContract.load(_contract(tmp_path, repo), pack_root=pack_defaults)
    scanner = outgoing_scan.Scanner(
        TermSet.of(
            contract.default_terms, contract.default_patterns,
            contract.default_identity_terms, contract.default_identity_patterns,
        )
    )
    rendered = outgoing_scan.scan_outgoing(
        repo, ref=_head(repo), baseline=None, scanner=scanner
    ).render()
    assert "rules applied:" in rendered
    assert "identity-only term(s)" in rendered


# --- EC-K: directory exemptions, and dead declarations that say so -----------

def test_a_directory_exemption_covers_everything_beneath_it(repo):
    """EC-K's criterion. Under fnmatch, `annotations/` matched nothing at all."""
    (repo / "annotations").mkdir()
    (repo / "annotations" / "gold.jsonl").write_text("mentions runtime pack internals\n")
    # `-f` because this host's global ignore rule excludes `*.jsonl`, which is
    # the very condition EC-J exists to catch. It surfaced here by accident,
    # exactly as it did on the real project — see `test_workspace_tracking`.
    _git(repo, "add", "-f", "annotations/gold.jsonl")
    _git(repo, "commit", "--quiet", "-m", "add annotations")

    scanner = outgoing_scan.Scanner(TermSet.of(terms=["runtime pack"]))
    report = outgoing_scan.scan_outgoing(
        repo, ref=_head(repo), baseline=None, scanner=scanner,
        content_exempt_paths=["annotations/"],
    )
    assert report.clean, report.render()
    assert report.exempted == ["annotations/gold.jsonl"]


def test_an_exemption_matching_nothing_is_reported_as_matching_nothing(repo):
    """The half that made the defect invisible: silence.

    With and without the exemption the two reports were byte-identical, so
    nothing distinguished 'exempted' from 'the declaration did nothing'.
    """
    (repo / "a.txt").write_text("ordinary content\n")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "--quiet", "-m", "first")

    scanner = outgoing_scan.Scanner(TermSet.of(terms=["absentword"]))
    report = outgoing_scan.scan_outgoing(
        repo, ref=_head(repo), baseline=None, scanner=scanner,
        content_exempt_paths=["nowhere/"],
    )
    assert report.unused_exemptions == ["nowhere/"]
    assert "DECLARED BUT MATCHED NOTHING: nowhere/" in report.render()


def test_a_clean_report_still_states_a_zero_exemption_count(repo):
    (repo / "a.txt").write_text("ordinary\n")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "--quiet", "-m", "first")
    scanner = outgoing_scan.Scanner(TermSet.of(terms=["absentword"]))
    rendered = outgoing_scan.scan_outgoing(
        repo, ref=_head(repo), baseline=None, scanner=scanner
    ).render()
    assert "0 file(s) content-exempt by declaration" in rendered


# --- EC-N: amending the tip does not reach an earlier blob -------------------

def test_a_finding_on_a_path_with_two_reachable_blobs_says_amending_will_not_clear_it(repo):
    """EC-N's criterion.

    Observed: 2 findings → reword + `--amend` → 1 finding, with the survivor in
    the preceding commit. The operator is shown a smaller number, which reads as
    progress rather than as an incomplete repair.
    """
    (repo / "notes.md").write_text("the runtime pack decides this\n")
    _git(repo, "add", "notes.md")
    _git(repo, "commit", "--quiet", "-m", "first version")
    (repo / "notes.md").write_text("the runtime pack still decides this\n")
    _git(repo, "add", "notes.md")
    _git(repo, "commit", "--quiet", "-m", "second version")

    scanner = outgoing_scan.Scanner(TermSet.of(terms=["runtime pack"]))
    report = outgoing_scan.scan_outgoing(repo, ref=_head(repo), baseline=None, scanner=scanner)
    assert report.blob_multiplicity["notes.md"] == 2
    assert "amending the tip will not clear the earlier one" in report.render()


def test_a_single_blob_finding_does_not_claim_an_amend_trap(repo):
    """The negative half: the advice must not fire where it does not apply."""
    (repo / "notes.md").write_text("the runtime pack decides this\n")
    _git(repo, "add", "notes.md")
    _git(repo, "commit", "--quiet", "-m", "only version")
    scanner = outgoing_scan.Scanner(TermSet.of(terms=["runtime pack"]))
    rendered = outgoing_scan.scan_outgoing(
        repo, ref=_head(repo), baseline=None, scanner=scanner
    ).render()
    assert "amending the tip" not in rendered


# --- EC-AA/AB: the staged diff, before the commit exists ---------------------

def test_the_staged_scan_catches_vocabulary_before_it_becomes_a_commit(repo):
    """Vocabulary in prose about the work, caught here rather than at closure."""
    (repo / "seed.txt").write_text("x\n")
    _git(repo, "add", "seed.txt")
    _git(repo, "commit", "--quiet", "-m", "seed")

    (repo / "test_thing.py").write_text('"""Exercises the runtime pack loader."""\n')
    _git(repo, "add", "test_thing.py")

    scanner = outgoing_scan.Scanner(TermSet.of(terms=["runtime pack"]))
    report = outgoing_scan.scan_staged(repo, scanner=scanner)
    assert not report.clean
    assert any(leak.subject == "test_thing.py" for leak in report.leaks)


def test_the_staged_gate_is_strict_where_the_history_gate_is_tiered(repo):
    """The asymmetry, and the hole it closes.

    Tiering keeps bare common words off committed blob content, because there
    they found four false positives and no true one, and clearing one cost a
    history rebuild. But process vocabulary
    in prose about the work — in a test docstring, say — uses
    exactly the bare words the tier stops applying.

    So the staged gate applies everything: there a false positive costs one
    reword before the text is committed, and the expense that justified tiering
    does not exist.
    """
    (repo / "seed.txt").write_text("x\n")
    _git(repo, "add", "seed.txt")
    _git(repo, "commit", "--quiet", "-m", "seed")

    (repo / "test_thing.py").write_text('"""Exercises the harness loader."""\n')
    _git(repo, "add", "test_thing.py")

    identity_only = TermSet.of(terms=["runtime pack"], identity_terms=["harness"])

    strict = outgoing_scan.scan_staged(
        repo, scanner=outgoing_scan.Scanner(identity_only, strict=True)
    )
    assert not strict.clean, "the staged gate must see a bare identity term in content"

    tiered = outgoing_scan.scan_staged(
        repo, scanner=outgoing_scan.Scanner(identity_only)
    )
    assert tiered.clean, "the history tiering must still exclude it, or nothing changed"


def test_the_staged_report_says_it_ran_strict(repo):
    """A stricter run that does not disclose its strictness is unauditable."""
    (repo / "seed.txt").write_text("x\n")
    _git(repo, "add", "seed.txt")
    _git(repo, "commit", "--quiet", "-m", "seed")
    (repo / "a.py").write_text("ordinary\n")
    _git(repo, "add", "a.py")
    scanner = outgoing_scan.Scanner(TermSet.of(terms=["absentword"]), strict=True)
    assert "strict" in outgoing_scan.scan_staged(repo, scanner=scanner).render()


def test_the_staged_scan_reads_the_index_not_the_working_tree(repo):
    """What gets committed is what the index holds.

    Reading the working tree passes a gate on text nobody is committing — and
    fails one on text nobody staged.
    """
    (repo / "seed.txt").write_text("x\n")
    _git(repo, "add", "seed.txt")
    _git(repo, "commit", "--quiet", "-m", "seed")

    (repo / "doc.md").write_text("clean text\n")
    _git(repo, "add", "doc.md")
    # Dirty the working tree *after* staging. The index is still clean.
    (repo / "doc.md").write_text("now mentions the runtime pack\n")

    scanner = outgoing_scan.Scanner(TermSet.of(terms=["runtime pack"]))
    assert outgoing_scan.scan_staged(repo, scanner=scanner).clean


# --- the vocabulary must not need a release per model generation --------------

#: Slugs a scan MUST catch: those in use, plus ones no release has heard of.
#: Written as a corpus rather than as today's names, because a test written
#: against today's names ages exactly the way the literal it replaces aged.
GENERATION_HITS = (
    "gpt-5",
    "gpt-5.6-terra",
    "gpt-5.3-codex-spark",
    "gpt-6-astra",
    "gpt-6-astra-max",
    "gpt-7",
    "GPT-7.1-vega",
    "gpt-8-nova-preview",
    "gpt-11",
    "gpt_6",
    "gpt6",
    "ChatGPT-5",
)

#: Legitimate public prose a scan MUST leave alone. A rule that fires constantly
#: on benign content manufactures pressure to exempt whole directories, which is
#: how a precise control becomes a hole — the measured reason the tiering exists.
GENERATION_MISSES = (
    "the ChatGPT subscription covers this",
    "a GPT model was used",
    "GPT is a transformer architecture",
    "GPTs are useful for summarisation",
    "Egypt-5 was the working title",
    "encrypt-5 rounds of the cipher",
    "gptcache is a caching layer",
    "the gpt directory holds the notes",
    "budget-5 line item",
    "chatgpt account settings",
    # A QUANTITY FOLLOWING A PRODUCT NAME. The first version of this pattern
    # allowed a space as a separator and fired on all three of these; an
    # independent reader found the first one, which is ordinary English and the
    # precise false-positive class the tiering rationale exists about.
    "I started using ChatGPT 2 years ago.",
    "we ran GPT 4 experiments last quarter",
    "GPT 6 came up in conversation",
)


def _default_terms():
    import json
    import pathlib

    from commit_gate import TermSet

    source = pathlib.Path(__file__).resolve().parent.parent.parent
    raw = json.loads((source / "policy" / "private-terms.default.json").read_text())
    return TermSet(
        terms=tuple(raw["terms"]),
        identity_terms=tuple(raw["identity_terms"]),
        patterns=tuple(raw["patterns"]),
        identity_patterns=tuple(raw["identity_patterns"]),
    )


@pytest.mark.parametrize("text", GENERATION_HITS)
def test_the_generation_pattern_catches_a_slug_no_release_has_heard_of(text):
    """Including on blob content: the literal it replaces was in the tier that
    applies everywhere, so generalising it must not quietly demote it."""
    offenders = _default_terms().offenders(text, content_surface=True)
    assert offenders, f"{text!r} scans clean; the vocabulary has aged again"


@pytest.mark.parametrize("text", GENERATION_MISSES)
def test_the_generation_pattern_leaves_legitimate_public_prose_alone(text):
    offenders = _default_terms().offenders(text, content_surface=True)
    generation = [rule for rule in offenders if "gpt" in rule.lower()]
    assert not generation, f"{text!r} fired {generation}; precision is the constraint"


def test_the_generation_pattern_covers_everything_the_literal_covered():
    """Deleting a rule is only safe if the replacement is a superset.

    The literal `gpt-5` was word-boundary matched, so it fired on `gpt-5` and on
    anything continuing with a non-word character. Every string it would have
    matched must still be caught.
    """
    import re

    literal = re.compile(r"(?<!\w)gpt\-5(?!\w)", re.IGNORECASE)
    terms = _default_terms()
    assert "gpt-5" not in terms.terms, "the literal is still declared; it was meant to be replaced"
    for text in GENERATION_HITS + GENERATION_MISSES:
        if literal.search(text):
            assert terms.offenders(text, content_surface=True), (
                f"the replaced literal matched {text!r} and the pattern does not: coverage lost"
            )


def test_a_new_generation_slug_needs_no_release(repo, tmp_path, pack_defaults):
    """End to end through the real gate, on a slug invented for this test.

    The whole claim of this change, run rather than reasoned about: a model
    identifier no release has ever heard of is caught by the shipped default
    vocabulary, with no edit to it.
    """
    (repo / "notes.txt").write_text(
        "the run used gpt-9-unheardof at high effort\n", encoding="utf-8")
    _git(repo, "add", "notes.txt")
    _git(repo, "commit", "--quiet", "-m", "add a note")

    contract = ProjectContract.load(_contract(tmp_path, repo), pack_root=pack_defaults)
    scanner = outgoing_scan.Scanner(
        TermSet.of(
            contract.default_terms, contract.default_patterns,
            contract.default_identity_terms, contract.default_identity_patterns,
        )
    )
    report = outgoing_scan.scan_outgoing(repo, ref=_head(repo), baseline=None, scanner=scanner)
    assert not report.clean, "a slug from a generation nobody has shipped scanned clean"


# --- the adopted Z.ai provider manifest's terms, in the two tiers ------
#
# The adopted Z.ai manifest declares `glm`, `zhipu` and `z.ai`, and the DEFAULT
# set is where they belong: a project extends this file, so a term declared only
# in the adopting project's own PROJECT.yaml protects none of the pack's other
# projects. Placement follows the tiering measured at the top of this module
# rather than a per-term judgement:
#
# * `zhipu` and `z.ai` are distinctive — no ordinary corpus spells them — so
#   they sit in the everywhere tier and reach blob content, where `the gateway
#   was api.z.ai` is exactly the attribution this vocabulary exists to catch.
# * bare `glm` is also the ordinary abbreviation for generalized linear models,
#   the `claude`/Jean-Claude collision met again in a second domain vocabulary
#   nobody chose: `fit a GLM with a logit link` and `sm.GLM(y, X)` are
#   legitimate public prose and statistics code. It sits in the identity tier,
#   caught where a person writes deliberately and absent from committed content.
#
# These run against the Scanner's own surfaces rather than over a Git range
# because a range read is refused outright in a worker that cannot nest the
# no-child barrier — the refusal this pack deliberately preserves. `scan_outgoing`
# passes exactly these `location` values to exactly this `Scanner.scan`, so the
# tier behaviour observable here is the behaviour the range gate applies.

#: Distinctive manifest terms: the tier that applies to blob content as well.
DISTINCTIVE_PROVIDER_TERMS = ("zhipu", "z.ai")

#: Deliberate attribution on the name surfaces a person writes on purpose.
PROVIDER_REF_NAMES = (
    "feature/glm-review",
    "vendor/zhipu-adapter",
    "vendor/z.ai-adapter",
)

#: Legitimate statistics prose and code. `bigglm` is in the corpus because the
#: term matcher is word-bounded, and an implementation matching substrings
#: would refuse it.
GLM_STATISTICS_CONTENT = (
    "Fit a GLM with a logit link over the survey weights.",
    "model = sm.GLM(y, X, family=sm.families.Binomial()).fit()",
    "bigglm scales the same estimator to larger frames.",
)


def _default_scanner(tmp_path, pack_defaults):
    """The shipped default vocabulary, read through the contract as gates do."""
    contract = ProjectContract.load(
        _contract(tmp_path, tmp_path / "project"), pack_root=pack_defaults
    )
    return outgoing_scan.Scanner(
        TermSet.of(
            contract.default_terms, contract.default_patterns,
            contract.default_identity_terms, contract.default_identity_patterns,
        )
    )


@pytest.mark.parametrize("term", DISTINCTIVE_PROVIDER_TERMS)
def test_a_distinctive_provider_term_reaches_blob_content(term):
    """Placement, first half. A term that applied only to names would leave
    provider attribution in a committed file clean, which is where it leaks."""
    assert term in _default_terms().offenders(
        f"the run went through {term}", content_surface=True
    )


def test_bare_glm_is_caught_where_a_person_writes_and_absent_from_content():
    """Placement, second half, in both directions.

    A tier declared in the JSON is a claim until behaviour shows it: `glm` must
    be caught on the deliberate surfaces and must not reach blob content, or
    `Fit a GLM with a logit link` is refused and the exemption pressure the
    tiering exists to prevent is back.
    """
    terms = _default_terms()
    assert "glm" in terms.offenders("route the work to glm for review", content_surface=False)
    assert "glm" not in terms.offenders("route the work to glm for review", content_surface=True)


def test_provider_attribution_in_blob_content_is_a_leak(tmp_path, pack_defaults):
    """The distinctive terms, on the content surface the range gate scans."""
    scanner = _default_scanner(tmp_path, pack_defaults)
    leaks = scanner.scan(
        "the run went through zhipu and the gateway was api.z.ai",
        location="blob", subject="run-notes.txt",
    )
    assert leaks and all(leak.kind == "private_term" for leak in leaks), leaks
    assert len(leaks) == 2, "both distinctive terms, not one of them"


def test_glm_attribution_in_a_commit_message_is_still_refused(tmp_path, pack_defaults):
    """The EC-M half that tiering must not disarm, for the new term."""
    contract = ProjectContract.load(
        _contract(tmp_path, tmp_path / "project"), pack_root=pack_defaults
    )
    term_set = TermSet.of(
        contract.default_terms, contract.default_patterns,
        contract.default_identity_terms, contract.default_identity_patterns,
    )
    violations = validate_message(
        "Add the loader\n\n- Route the work to glm for review\n- Record the outcome\n",
        term_set,
    )
    assert any(v.rule == "PRIVATE_TERM" for v in violations), violations


@pytest.mark.parametrize("ref", PROVIDER_REF_NAMES)
def test_a_ref_name_carrying_a_provider_term_is_still_refused(tmp_path, pack_defaults, ref):
    """Ref names are written deliberately, so they keep the full vocabulary."""
    scanner = _default_scanner(tmp_path, pack_defaults)
    leaks = scanner.scan_name(ref, location="ref_name", subject="ref")
    assert any(leak.kind == "private_term" for leak in leaks), leaks


def test_a_repository_path_carrying_glm_is_still_refused(tmp_path, pack_defaults):
    """A path is a label a person chose; the identity tier reads it.

    The cost side of the placement, kept visible: a statistics project that
    names a directory `glm` is refused and must rename it, exactly as a project
    with `claude` in a path is today.
    """
    scanner = _default_scanner(tmp_path, pack_defaults)
    leaks = scanner.scan_name("glm/session-notes.md", location="path", subject="path")
    assert any(leak.kind == "private_term" for leak in leaks), leaks


def test_a_worker_identity_carrying_glm_is_still_refused(tmp_path, pack_defaults):
    scanner = _default_scanner(tmp_path, pack_defaults)
    for role in ("author", "committer"):
        leaks = scanner.scan(
            "GLM Coding Worker <glm@example.invalid>", location=role, subject="sha"
        )
        assert any(leak.kind == "private_term" for leak in leaks), (role, leaks)


@pytest.mark.parametrize("text", GLM_STATISTICS_CONTENT)
def test_legitimate_glm_statistics_prose_and_code_stay_clean_in_content(
        tmp_path, pack_defaults, text):
    """The measured half of the placement, with no exemption declared: these
    are the `Jean-Claude Martin` of this term."""
    scanner = _default_scanner(tmp_path, pack_defaults)
    assert scanner.scan(text, location="blob", subject="analysis.py") == [], text


def test_the_staged_gate_still_sees_glm_in_statistics_prose(tmp_path, pack_defaults):
    """The asymmetry, stated rather than hidden.

    The staged gate is strict, so GLM in staged statistics prose surfaces
    there — where the remedy is one edit before the text is committed — while
    the history gate stays tiered. If this ever reads as a defect, the fix is a
    project vocabulary decision, not a quiet widening of the default.
    """
    tiered = _default_scanner(tmp_path, pack_defaults)
    strict = outgoing_scan.Scanner(tiered.vocabulary, strict=True)
    prose = GLM_STATISTICS_CONTENT[0]
    assert tiered.scan(prose, location="blob", subject="analysis.py") == []
    assert any(
        leak.kind == "private_term" for leak in strict.scan(prose, location="blob", subject="analysis.py")
    )


def test_project_additions_extend_the_provider_terms_rather_than_replacing_them(
        tmp_path, pack_defaults):
    """EC-H's property, for the new terms: an adopting project that declares
    its own word keeps the manifest terms without naming them."""
    contract = ProjectContract.load(
        _contract(tmp_path, tmp_path / "project",
                  'private_terms:\n  project_additions: ["projectword"]\n'),
        pack_root=pack_defaults,
    )
    with_project_terms = TermSet.of(
        (*contract.default_terms, *contract.project_terms),
        (*contract.default_patterns, *contract.project_patterns),
        contract.default_identity_terms,
        contract.default_identity_patterns,
    )
    assert "glm" in with_project_terms.offenders("route the work to glm", content_surface=False)
    assert "zhipu" in with_project_terms.offenders(
        "the run went through zhipu", content_surface=True
    )
