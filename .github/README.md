# AI Engineering Harness

**An engineering system for building software with AI coding agents from several vendors, in which no agent's
report is taken on trust and a person keeps the final say.**

<img src="assets/mission-control-concept.svg" width="100%" alt="Mission Control concept with synthetic data: an overall dashboard across six projects. The overall state is in progress, with four of six projects in progress or in review and one decision waiting for a person; the next action, proposed by the AI coordinator, is for a person to approve a release. Over the last 24 hours, 247 of 300 tasks were verified and 262 of 275 reviews passed; evidence is up to date in 11 of 12 repositories, and 7 of 12 AI agents are in use. Further panels show the AI agents and their states, the reviews, the evidence, the verified tasks and agent load over 24 hours, the agent slots, a table of the six projects and recent activity.">

*Mission Control concept · Synthetic demonstration data.*

In plain terms: AI coding agents are programs, driven by AI models, that read and write code. Here, one AI
agent, the *coordinator*, divides a software task and gives each part, with clear limits, to other AI agents,
the *workers*. The workers write code and report what they did. The coordinator re-runs the checks itself,
independent AI reviewers then look for mistakes, and the results and decisions are written down. A person sets
the limits and approves the steps that matter. The *Runtime Pack*, this repository, is the versioned core of the
harness: the written procedures the coordinator follows, its rules and templates, and the tools that check the
work.

**Why it matters.** Coding agents work quickly, but their reports about their own work can be wrong: a test an
agent wrote may pass even when the code is broken. Models from different vendors have different strengths, and
one can check another's work, but only if all of them work to a shared process with independent checks. Long
runs also need a way to show what is finished, stuck or waiting for a person. Calling several models is easy;
knowing which of their results to trust is the hard part.

**What makes it different.** Trust is earned for one exact configuration (the coding tool, model, settings and
kind of task), never assumed from a model's name. The coordinator follows the pack's written procedures, and
every result must pass the pack's checks, whichever vendor's model produced it. Because the rules live in one
versioned pack, every project can use the same ones and prove exactly which version it runs. If something the
rules need cannot be confirmed, the work stops there: the answer is no. Releases, budgets and publication are
recorded human decisions, because those choices carry risks that should not rest on an AI's report.

**Who made it.** Designed and directed by one engineer, who set its architecture and governance rules and made the
release decisions; implemented by AI coding agents (a coordinator model and the workers it dispatches) working under
the system's own rules.

**How one task flows through it**

1. A person sets the goal, the scope and the budget.
2. The coordinator divides the work and gives each worker a brief: written instructions saying what it may
   change and which checks must pass.
3. Each worker returns its code changes and a report.
4. The coordinator re-runs the checks itself; a test that could never fail does not count.
5. Independent reviewers, other AI agents starting fresh, try to find faults. Significant changes (the pack
   calls them material) get two reviewers, one from a different vendor where available.
6. The result is recorded. Nothing is pushed (sent to a shared copy) or released without a person's decision.

<img src="assets/architecture.svg" width="100%" alt="Diagram of the six roles and how one task passes between them, numbered as the six steps above. The human sets the goal, the scope and the budget (1), and decides at named checkpoints: releases, budgets, pushes. Decisions go down to the AI coordinator and evidence comes back up. The AI coordinator, the AI workers and the AI reviewers work inside the Runtime Pack, the versioned rules and checks that govern them; it starts nothing by itself. The coordinator sends each AI worker a brief (2) and gets a report back (3), re-runs the checks itself (4), and sends the claims to the AI reviewers, who start fresh and return findings (5); findings go back to the workers to be fixed. The coordinator reads and records each step in the project record, in files and Git (6). Rules: every report re-run; fresh reviewers, two for significant changes; every step recorded; nothing released or pushed without a person.">

*The six roles and how one task passes between them; the numbers follow the six steps above. The Runtime Pack
(this repository) is the set of rules and checks that govern the AI roles; it starts nothing by itself.*

- **Latest release: 2.6.1** — `QUALIFIED_AND_FROZEN` since 2026-11-19, on `main` and `stable/2.6.1`. It quarantines untrusted observation rows and waits individually, and blocks on their count. The grade is PATCH under the recorded D36-enforcement ruling.
- **Previous release: 2.6.0** — `QUALIFIED_AND_FROZEN` since 2026-11-10 and unchanged, on `stable/2.6.0`. 2.5.0 remains frozen on `stable/2.5.0`.

**Requirements:** macOS first (on other systems, governed Git reads, explained in section 6, are refused) · Python
3.12 or newer (the tools need no extra packages; the tests need pytest) · Git.

## Contents

The opening is written for every reader; sections 1–3 explain the idea and the roles; sections 4–10 show how it
works and how to try it; sections 11–14 cover status, limits, layout and licence.

1. [What this is, and what it is not](#1-what-this-is-and-what-it-is-not)
2. [Why it exists](#2-why-it-exists)
3. [Roles and boundaries](#3-roles-and-boundaries)
4. [A unit of work, end to end](#4-a-unit-of-work-end-to-end)
5. [Working with several AI vendors](#5-working-with-several-ai-vendors)
6. [Safety and fail-closed behaviour](#6-safety-and-fail-closed-behaviour)
7. [Releases, pinning and multiple projects](#7-releases-pinning-and-multiple-projects)
8. [Quick start](#8-quick-start)
9. [A one-minute example](#9-a-one-minute-example)
10. [Evidence: tests and independent review](#10-evidence-tests-and-independent-review)
11. [Status and roadmap](#11-status-and-roadmap)
12. [Limitations](#12-limitations)
13. [Repository layout](#13-repository-layout)
14. [Licence](#14-licence)

**Key terms, in plain words**

- **AI coding agent:** a program driven by a language model that can read and write code when asked.
- **Model:** the AI system that does the reasoning; one vendor may offer several.
- **Coordinator and workers:** the coordinator plans, assigns and checks work. Each worker does one limited task.
- **Runtime Pack:** this repository's versioned procedures, rules, templates and checking tools. It starts no work
  by itself.
- **Vendor:** the company behind an AI model, such as Anthropic, OpenAI or Z.ai.
- **Configuration:** the exact coding tool, model, settings and task type used together.
- **Repository:** a project's files together with their Git history.
- **Git, commit and branch:** Git keeps file history. A commit records a change; a branch names a line of changes.
- **Push:** sending commits to another copy of a repository, such as one on GitHub.
- **Release, frozen and pin:** a release is a numbered pack version. A frozen version does not change. A project
  pins the exact version it uses so it can check its identity.
- **Material change:** a significant change; it needs a frozen design and two independent reviewers.
- **Adapter:** a small program that lets the coordinator drive another vendor's coding tool.
- **Governed Git read:** a read of a repository made under the pack's rules, inside the macOS sandbox, so that Git
  cannot start any program.
- **Gate:** checks that must pass before work counts, a release is frozen or anything is published.
- **Fail-closed:** if a required fact cannot be established, the answer is no.
- **Test suite:** automatic checks of what the software does.

## 1. What this is, and what it is not

AI Engineering Harness is a local engineering system for software work with several AI coding agents. It is not a
collection of prompts or scripts: it is a governed way of working, with its own rules, tools and records. A person
directs the work; an AI coordinator gives bounded tasks to workers and checks their results. Independent reviewers
look for faults. Files and Git keep the decisions and evidence.

The Runtime Pack is the reusable core. It contains written procedures for the coordinator, policy, project
file templates and small Python tools that keep no project state between runs. It gives different projects the
same rules without taking authority away from their owners. Its design brings five things into one workflow: work
routed by recorded results, independent review, written evidence, fixed budgets and human decisions.

The two dashboard images on this page, at the top and in section 4, are design concepts with synthetic data: they
are not screenshots, and not everything they show exists yet. Today, the harness shows a project's state as a
read-only web page, rebuilt from the project's files by `tools/projection.py --html`; `tools/console.py` shows
several projects at once. The live dashboard (`tools/live_dashboard.py`) and the read-only Mission Control interface
(`tools/mission_control_server.py`) serve the same state on the local machine only.

Its main boundaries are:

- Workers cannot make their own reports authoritative. The coordinator checks them again.
- Qualification belongs to a configuration, not a model brand or family. A configuration that has never been run
  qualifies for nothing.
- Unknown or unsafe inputs cause a named refusal, rather than a guessed answer.
- A project pins an exact frozen release. A fix to that release requires a new one.
- A person decides at named checkpoints, including budgets, exceptions, pushes, releases and publication.

## 2. Why it exists

Coding agents can produce useful changes, but the surrounding process determines whether those changes can be
trusted. Six recurring problems shaped this system:

- Agents can report passing checks that did not run or could never fail.
- A model's ability changes with its coding tool, settings, task and restricted running environment.
- A long task can stall, run out of capacity or finish without anyone noticing.
- Even reading a repository with Git can start programs named in that repository's own Git settings, on the
  reader's machine.
- Private information can appear in messages, file paths, notes or history before a push.
- Written rules can drift away from what the tools actually enforce.

The pack turns these risks into checks and recorded steps. The person keeps decisions that require judgement.

The design followed a measured failure. Its predecessor kept project state and authority in a software
"kernel": the part that remembered the project between runs. That stateful part failed four audit rounds,
while its small stateless checkers, which keep nothing between runs, survived each one
(`CHANGELOG.md`, 2.0.0-wave-a; `DECISIONS.md` D1). The pack kept the checkers. Written procedures, project
records and human decisions now carry authority.

## 3. Roles and boundaries

Six roles divide the work. The diagram above shows what passes between them.

- **Human:** sets the goals and decides at the named points of a 17-row decision matrix
  (`policy/hitl-matrix.md`). If a decision-maker who is needed is unavailable, the work waits: unavailability
  never counts as permission.
- **AI coordinator:** plans, assigns, checks and combines the work. It alone writes to governed branches, the
  branches that hold the project's accepted history. It keeps no lasting project state inside software: what
  must survive is written to files.
- **Runtime Pack:** supplies procedures, policy, templates and stateless checks. It does not launch agents, hold
  project state or decide for the person.
- **AI workers:** use a bounded brief to produce changes and reports. They cannot commit to governed branches or
  grant themselves authority; external adapters (small programs that drive another vendor's coding tool) are
  installed and pinned separately.
- **Independent reviewers:** start with fresh context and try to find faults. They do not change the work they
  review, and they read neither its design documents nor the reports on its repairs.
- **Project record:** stores scope, progress, findings, decisions and evidence in files and Git. It is the single
  authoritative account; nothing duplicates it elsewhere.

The pack's procedures (its skills) name roles, not vendors. Vendor names appear mainly in its policy and evidence
log, some templates, a few tools, the tests and the historical records. In this project's own use, the
coordinator runs as Claude Opus in Claude Code; workers have included Claude Code subagents and the OpenAI Codex
CLI and, on the 2.6.0 line, Z.ai's GLM models through an Anthropic-compatible adapter.

The coordinator dispatches workers. The pack has no background dispatcher or service that starts them.

## 4. A unit of work, end to end

These steps are `SHIPPED` in 2.5.0 and carry into 2.6.0. The 2.6.0 release refines routing, billing and capacity
checks and adds machine admission, artifact and temporary-scope tooling; it does not change the basic flow.

1. **Pin and open.** A project contract (`PROJECT.yaml`) records the exact release. `tools/pack_pin.py` checks it.
   `tools/capability_open.py` combines pin, adapter, project context and design readiness for one block of work.
   An adapter is checked by a digest, a fingerprint of its files (`tools/adapter_pin.py`).
2. **Design before code.** For a material change, a frozen design names alternatives, failure modes, authority
   boundaries and expected checks. Independent readers try to find faults before coding. The design gate rejects
   a design frozen against a file tree that already contains its implementation (`tools/design_record.py`, D25).
3. **Brief and dispatch.** A worker gets a frozen brief with a write ceiling: the files it may change. Work that
   changes files runs in a restricted environment; only read-only work may run without one (`tools/confine.py`).
   Dispatch also checks known capacity and the configuration's own qualification (`tools/capacity.py`,
   `tools/qualification.py`, `tools/routing.py`).
4. **Wait without losing track.** Deadlines are declared before launch. The pack derives waiting state from files,
   so a job that has finished is recorded as finished even if nobody was watching (`tools/continuation.py`). It
   checks several signs of life and classifies bounded output before a retry (`tools/progress.py`,
   `tools/task_output.py`).
5. **Verify.** The coordinator reruns checks. For a targeted test, the pack confirms the intended tests were
   selected; a zero exit code alone cannot show that (`tools/selector_evidence.py`). Evidence is indexed by its
   contents and kept with owner-only access (`tools/evidence_put.py`, `tools/evidence_index.py`).
6. **Audit and repair.** Routine work gets one fresh, blind reviewer. A sample picked by a fixed formula, which
   the coordinator cannot steer, also gets a cross-vendor review. Material work gets two reviewers, one
   cross-vendor where available; a substitute requires a recorded human decision (`skills/core/audit-strategy.md`,
   `policy/auditor-strategy.md`). Repair must reproduce the
   fault, find its cause and show that a check detects it before fixing it (`skills/core/repair.md`). Repair
   budgets stop work with an open material finding when exhausted (`policy/BUDGETS.md`).
7. **Close.** `tools/close_attestation.py` lists every declared validation profile, including any that did not
   run, marked `UNRUN`. An omitted check cannot disappear from the closure record.
8. **Publish through gates.** History scans inspect each reachable occurrence (`tools/publication_history.py`,
   `tools/outgoing_scan.py`). Commit messages follow a structure and private-vocabulary contract
   (`tools/commit_gate.py`). The publication gate checks the allowed source, reachability, exact push mapping
   and receiving copy after a push (`tools/publication_gate.py`).
9. **Release.** Version changes are derived from the code surface and from answers compared with the previous
   frozen release (`tools/surface_diff.py`, D28). A human records the freeze decision. Projects move to a new
   version at a named work boundary with a rollback path (`tools/pack_migration.py`).

The concept below shows one project's tasks from brief to review, and the decisions waiting for a person.

<img src="assets/dashboard-concept.svg" width="100%" alt="Project-level verification concept with synthetic data: the project's state, with a progress ring at 70 percent verified; the next authorised action; work in flight with three AI workers and the step each task has reached; independent checks, with the latest test run, the last 12 runs and today's reviews; the path from a worker's report to verified work; human approvals; and the capacity left for two vendors, with a third vendor's capacity unknown and not used.">

*Project-level verification concept · Synthetic demonstration data.*

## 5. Working with several AI vendors

All vendors' workers follow the same brief, evidence and review rules. A qualification says that one exact
configuration has worked for a type of task; it does not endorse a whole model family.

- **Identity has nine parts:** surface, family, client, observed model, effort, isolation, network,
  authentication class and task class. If any part is missing, the record qualifies nothing
  (`tools/qualification.py`).
- **Ability and availability are separate.** Evidence that a configuration can do a task does not show that it
  can start now (`tools/routing.py`).
- **The log is authoritative.** Dispatch observations go into append-only `policy/observations.jsonl` (62 rows at
  the 2.6.0 freeze). The routing table is rebuilt from those rows. Tests compare its figures with the log.
  Adverse observations remain visible.
- **Independence is judged by model vendor from 2.6.0.** A different gateway does not make the same
  vendor's model independent (D30). The line also rehearsed registering a third model family, reported
  unauthorised and then authorised, with no vendor name reaching the routing or provider-manifest tools.

## 6. Safety and fail-closed behaviour

If a required fact cannot be established safely, a gate refuses the operation and explains why.

- **Governed Git reads block repository-controlled programs.** The tool constructs a fresh Git directory with
  blank configuration. It denies child programs with macOS Seatbelt, the built-in macOS sandbox, and checks Git's
  own Trace2 record for any attempt to start one. Without that barrier, the read is refused.
- **Publication checks the complete route.** A clean working tree is insufficient. The gate checks an allowed
  source ref (a named pointer into history), reachability, an exact push mapping and the receiving copy
  afterwards (`tools/publication_gate.py`, D7).
- **Private vocabulary is checked in context.** Credentials, machine paths, identifiers, prompts, session state
  and quota history must stay out of version control. A tiered vocabulary distinguishes commit-message terms
  from terms that are noise in content (`skills/core/public-safety.md`, D9, D16).
- **Billing must be proven from 2.6.0.** A route is refused unless its billing is shown to be an
  authorised subscription, an explicitly authorised prepaid balance or a local pool, regardless of credentials in the
  environment (D29, D32).
- **Autonomy has limits.** Repair and audit counters can stop work. A 17-row matrix names the decisions a person
  makes, including pushes, credentials, destructive actions, scope, budgets and exceptions
  (`policy/hitl-matrix.md`).

## 7. Releases, pinning and multiple projects

A frozen release never changes. Each project records which one it uses and checks that identity.

<img src="assets/pinned-projects.svg" width="100%" alt="Diagram of two example projects pinning one frozen release. Runtime Pack 2.5.0 is qualified and was frozen by a person's decision; a fix is a new release. Project A and Project B each pin it by four fields (root path, version, revision and tree digest), check the pin with the release's own pin tool, and keep their own records: scope, progress, findings and decisions; their runs never change the pack. Runtime Pack 2.6.0 is also qualified and frozen; a project may move to it deliberately, at a capability boundary, and keeps its pin on 2.5.0 until it does.">

*Projects pin one frozen release and keep their own records; 2.5.0 and 2.6.0 are both frozen, and a project moves between them deliberately.*

- **One version and manifest.** `VERSION` names the version. `PACK_MANIFEST.json` records its state, file-tree
  fingerprint, qualified test population and gate record. A human freezes a named candidate after its gate.
- **A four-field pin.** A project records the pack's root path, version, full 40-character revision and tree
  digest. It checks all four and the `QUALIFIED_AND_FROZEN` state with that release's own `tools/pack_pin.py`
  (D11, D13, D18).
- **Several projects can use different releases.** Each has its own operational records. No project run changes
  its pinned pack.
- **Adoption is deliberate.** A newer release is information, not an obligation: a project moves to it
  deliberately, at a capability boundary, with a rollback path (`tools/pack_migration.py`, D21).
- **Declarations have one source.** The project contract supplies the gates' shared facts
  (`tools/project_contract.py`). Project context is checked for identity, never judged for content
  (`tools/project_context.py`).

## 8. Quick start

Clone the repository with GitHub's **Code** button. From your local checkout, run:

```text
cd ai-engineering-harness
git switch stable/2.6.1    # the latest frozen release; stable/2.6.0 and stable/2.5.0 remain available

# macOS: governed Git reads forbid child processes, and Apple's /usr/bin/git is a shim
# that may need to start one (xcodebuild) to find the real binary. Put the real git
# first on PATH, for this shell only:
export PATH="$(xcode-select -p)/usr/libexec/git-core:$PATH"

python3 tools/pack_pin.py . --version "$(cat VERSION)" --sha "$(git rev-parse HEAD)" \
    --digest "$(python3 -c 'import json;print(json.load(open("PACK_MANIFEST.json"))["tree_digest_sha256"])')" \
    --state "$(python3 -c 'import json;print(json.load(open("PACK_MANIFEST.json"))["state"])')"
# -> pack pin verified: .

# .venv/ is ignored, and exempt from the pin check:
python3 -m venv .venv && . .venv/bin/activate
python3 -m pip install pytest
python3 -m pytest tools/tests/test_commit_gate.py -q   # 88 tests
python3 -m pytest tools/tests/ -q                      # the full suite: about 25 minutes
```

On macOS, `xcode-select -p` locates the active developer tools, and the PATH step selects their real `git` for
this shell only. Governed reads hide the directory that contains the checkout from Git, so a `git` kept there
(for example `~/bin/git` for a checkout directly under `~`) cannot be used. On Linux and other systems, governed
Git reads are refused by design, so the pin check and the tests that use them do not pass there; the other Python
tools are portable.

## 9. A one-minute example

Check a commit message against the pack's structure and default private vocabulary:

```text
cat > /tmp/msg.txt <<'EOF'
fix(gitread): refuse helper programs named by repository configuration

- Refuse configuration keys that name a program to run.
- Pin the refusal with a regression test.
EOF
python3 tools/commit_gate.py --default-terms . /tmp/msg.txt
# vocabulary: 37 term(s), 16 identity-only term(s), 7 pattern(s), 1 identity-only pattern(s); read from …
# VALID
```

The command prints the vocabulary file's identity, then `VALID` or a reason for refusal. It rejects private
terms, extra structured trailers (the 'Key: value' lines at the end of a message) and hidden characters.

Derive qualification and routing from the evidence log:

```text
python3 tools/qualification.py policy/observations.jsonl
python3 tools/routing.py policy/observations.jsonl
```

`qualification.py` separates each exact configuration's record from the advisory history of its model family.
`routing.py` reports which configurations qualify. Availability stays `UNKNOWN` because these commands read
records; they do not dispatch work.

The [Quick start](#8-quick-start) pin check uses values from the checkout itself. It checks internal
consistency. A consuming project verifies its recorded version, revision, digest and state against the release
it pinned ([section 7](#7-releases-pinning-and-multiple-projects)).

## 10. Evidence: tests and independent review

The pack has tests of normal behaviour, tests designed to break its guards and independent AI review.

- **The suite.** The previous 2.6.0 release is on `stable/2.6.0`; 2.6.1 is on `main` and
  `stable/2.6.1`. The 2.6.1 manifest records a population of 5,915 collected tests.
  The fresh-clone suite on this public tip, run before these measured figures were written into the three edition pages, reported 5,913 passed and 2 skipped of 5,915 collected tests, with no failures (macOS, Python 3.14.0). The historical qualification
  counts in `CHANGELOG.md` and the gate records describe their respective pre-freeze trees. The
  `tests.passed` field of `PACK_MANIFEST.json` records the collected population, not a guarantee
  that every test passes on every host.
- **Tests of the tests.** A meta-test checks for assertions that cannot fail
  (`tools/tests/test_no_oracle_is_vacuous.py`). Mutation tests break guards on purpose to see whether the tests
  catch the change (`docs/acceptance/rp2.5.0-mutation.py`).
- **Differential acceptance.** Deliberately hostile repositories and comparisons with the previous frozen
  release exercise governed Git reads (`docs/acceptance/`).
- **Records are checked.** Tests recompute figures in the changelog, manifest and gate records
  (`tools/tests/test_release_integrity.py`).
- **Blind independent audits.** Since 2.3.0, material designs face independent review before implementation
  (D25). Releases close with blind audits, one cross-vendor where available, followed by bounded repair.

**Notes on running the tests**

- The suite needs a Git identity because some tests commit using the machine's own identity. Set `user.name`
  and `user.email`, for example with `git config --global`. Do not export `GIT_AUTHOR_*` or
  `GIT_COMMITTER_*` variables in the test shell.
- Two wait tests are timing-sensitive. They create the file before declaring the wait, and the declaration has
  only whole-second precision. Crossing a second boundary can make the file look too old and cause a correct
  refusal. Details: [test timing notes](PUBLIC_EDITION.md#known-timing-sensitive-tests).
- Some fixtures contain hidden Unicode characters on purpose to test the commit gate. GitHub may flag them.

## 11. Status and roadmap

Status words: **`QUALIFIED_AND_FROZEN`** means a gate qualified the release and a human recorded its freeze; it
never changes and a project may pin it. **`SHIPPED`** means part of a qualified release. **`IN_PROGRESS`** means
development, not qualified and not to be pinned. **`PLANNED`** means a recorded candidate with a trigger, not a
commitment.

| Version | Date and theme | Status |
|---|---|---|
| 2.0.0 | 2026-08-13 · hybrid architecture | superseded |
| 2.1.0 | 2026-08-15 · first project's evidence | superseded |
| 2.1.1 | 2026-08-15 · release integrity | QUALIFIED_AND_FROZEN |
| 2.2.0 | 2026-08-21 · adapter and tool integrity, execution truth | QUALIFIED_AND_FROZEN |
| 2.3.0 | 2026-09-05 · durable execution, liveness, capacity, history safety | QUALIFIED_AND_FROZEN |
| 2.4.0 | 2026-09-05 · qualification by configuration | QUALIFIED_AND_FROZEN |
| 2.4.1 | — · Git read repairs; convergence blocker | never released (IN_PROGRESS) |
| 2.5.0 | 2026-09-10 · constructed Git read boundary | QUALIFIED_AND_FROZEN — earlier release |
| **2.6.0** | 2026-09-19 → 2026-11-10 · providers, billing, capacity freshness, machine admission, artifacts, Mission Control | QUALIFIED_AND_FROZEN — previous release (MINOR, under a documented exception) |
| **2.6.1** | 2026-11-19 · per-element quarantine for observations and waits | QUALIFIED_AND_FROZEN — latest release (PATCH under the D36-enforcement ruling) |

See [release notes](RELEASE_NOTES.md) for each version and `CHANGELOG.md` for the full record. The recorded work
spans 337 historical commits and seven qualified releases through 2.6.1.

**2.6.1** is the latest release on `main` and `stable/2.6.1`. It is a PATCH under the founder's D36-enforcement ruling and records 5,915 collected tests. The public tip carries its own digest; the frozen 2.6.0 and 2.5.0 refs remain pinnable. See the [release notes](RELEASE_NOTES.md) and `docs/RP2.6.1-GATE.md`.

**2.6.0** was the latest release and remains on `stable/2.6.0`. It was frozen on 2026-11-10 by a recorded human decision against a
named pre-freeze candidate. A project may pin the tip of `stable/2.6.0` at its next capability boundary and verify it with
the release's own `tools/pack_pin.py`; the manifest records this repository's own digest (section 7). The root
`README.md` is the frozen release text: where its verify command shows `<FREEZE_SHA>` and `<FREEZE_DIGEST>`, use the
pinned commit's id (`git rev-parse stable/2.6.0`) and the digest its manifest records. The history commit titled "chore(release): qualify and freeze release 2.6.0"
(`9844c60a563b`) records the development repository's digest and does not verify against its own tree here. The grade is **MINOR** by an explicit decision rather than by the ordinary rule: some answers on the adopted 2.5.0 contract change, which D11 and D28 would ordinarily grade MAJOR, and `DECISIONS.md` D38 (2026-11-10) records the exception.
The exception covers the changed direct-construction requirement for refusing `Decision` instances, the default temporary-scope behaviour, vendor-slug refusal, bounded ranked-report text, and observation-log exception type and wording. The opt-in `CAPACITY.json` writer has a disclosed rollback cost: a project returning to the 2.5.0 pin
restores its capacity file from before the migration, because changing the pin alone does not. The gate record is
`docs/RP2.6.0-GATE.md`.

**2.5.0**, an earlier frozen release, stays on `stable/2.5.0`, unchanged, and every project pinned to it stays
pinned to exactly what it verified. Its governed Git reads use a constructed directory and deny child
programs. Its gate record includes a differential against 2.4.0 (the same reads run on both releases and their
answers compared) over 49 fixture repositories and 200 read forms. It also includes a hostile-repository matrix,
mutation tests and two independent certifications that ended ready.

**What 2.6.0 adds (with tests)**

- Providers are declared as validated manifests, with a billing-route check (`tools/provider_manifest.py`).
- Review independence is judged by model vendor, and routing can report eligible configurations
  (`tools/routing.py --eligibility`).
- Provider quota readings, whether taken by a tool or entered by a person, record when they were taken, so their
  freshness can be checked
  (`tools/resource_observation.py`). Capacity pools use that freshness, and one validated writer updates the
  capacity record (`tools/capacity.py`, `tools/capacity_record.py`).
- A read-only-mode test covers the tools it enumerates (`tools/tests/test_readonly_modes.py`). A rehearsal registered a
  third model family without any vendor name reaching the routing or provider-manifest tools.
- Machine admission: a pre-dispatch gate that admits, defers or refuses a task from observed machine capacity,
  with a 30 GiB floor of physically free storage by default (`tools/machine_admission.py`).
- Artifact lifecycle reporting, an append-only artifact registry with integrity status, and owned temporary scopes
  with a ledger (`tools/artifact_lifecycle.py`, `tools/artifact_registry.py`, `tools/temp_scope.py`).
- Mission Control: a read-only browser interface served on the loopback address only, and a live dashboard
  (`tools/mission_control/`, `tools/live_dashboard.py`).

**Documented exceptions and limits of 2.6.0** (`CHANGELOG.md`, `docs/RP2.6.0-GATE.md`)

- Without a cost policy, legacy subscription and prepaid capacity calls can still reach arithmetic although their
  billing facts are unproved.
- A stale, unknown (future-dated included) or unavailable capacity observation can still return `DISPATCH_SERIALLY`
  with `may_dispatch=True`; the eligibility report separately makes such rows ineligible.
- The read-only CLI oracle covers its enumerated tools only. The independent cross-vendor review was static and
  read-only. Browser checks did not establish Safari, real-device or interaction behaviour, and the 320 px
  navigation strip and clipped closed-select text remain accepted layout limitations.
- The live dashboard page (`tools/dashboard.html`) had no browser acceptance: its checks are offline and unit-level
  only.

**Not part of 2.6.0**

- Bounded gate waits with a truthful `PAUSED` state, and quarantine for evidence rows and wait records (capacity
  records are quarantined per element in 2.6.0).
- An adapter function-probe basis.
- Extending the read-only CLI oracle beyond its enumerated tools.

The gate record's description of the release subject and `DECISIONS.md` D36 name some of these as originally planned.

`PLANNED` evolution candidates in `PACK_MANIFEST.json` include a durable event log, a multi-year activity
calendar, measured yield from same-family and cross-vendor audits, an execution-trace check shipped as a tool,
and read-only enumeration of a bundle's objects. Each has a trigger. The manifest also records deferred work.

## 12. Limitations

- **macOS-first:** governed Git reads need the macOS sandbox and are refused on other hosts. The remaining
  toolbelt is portable Python.
- **Local and single-user:** this is not a hosted service, multi-user platform or worker dispatcher.
- **Separate adapters:** worker adapters are installed outside the pack and pinned by digest.
- **Known limits of 2.6.0:** [section 11](#11-status-and-roadmap) lists its documented exceptions and accepted limitations.
- **Test notes:** Git identity, timing-sensitive tests and hidden Unicode fixtures are covered in
  [section 10](#10-evidence-tests-and-independent-review).

## 13. Repository layout

```text
ai-engineering-harness/
├── README.md          # pack guide
├── VERSION            # version
├── PACK_MANIFEST.json # identity
├── CHANGELOG.md       # changes
├── DECISIONS.md       # decisions
├── skills/core/       # procedures
├── policy/            # rules, logs
├── templates/         # for projects
├── tools/             # Python tools
│   └── tests/         # tests
├── docs/              # gate records
└── .github/           # page, assets
```

**In numbers**

| Measure | 2.5.0 / 2.6.0 |
|---|---|
| Tool modules | 40 / 53 |
| Lines of tool code | 29,780 / 46,484 |
| Test modules | 52 / 74 |
| Lines of tests | 33,282 / 64,478 |
| Files in `templates/` | 24 / 28 |
| Recorded decisions | 28 / 38 |

`policy/` holds routing evidence, budgets, approvals and private-term defaults. `templates/` holds files that
projects copy and fill in. `docs/` holds gate records, designs and acceptance checks. `.github/` holds this page and
its images, the release notes and [notes on this repository's history](PUBLIC_EDITION.md). Decisions are numbered
D1–D28 in 2.5.0 and D1–D38 in 2.6.0.

## 14. Licence

No licence has been granted yet. Until one is added, all rights are reserved by the author: you are welcome to
read the code here, but copying, modifying or redistributing it requires permission.

This is a personal engineering project and is not currently set up for outside contributions; issues and
questions are welcome.
