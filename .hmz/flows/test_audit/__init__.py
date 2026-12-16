"""Test audit: two auditors find a project's test gaps, a fresh reviewer weeds out the false ones.

    hmz exec -f test_audit -a coverage_auditor=claude/claude-opus-5:high \\
        -a quality_auditor=claude/claude-haiku-4-5 -a reviewer=claude/claude-opus-5 \\
        -p budget.cost=10 "audit the checkout module's tests"

The test suite is run by the flow itself, so its output is fact rather than claim. Two
auditors read the repository against it -- one for coverage gaps, one for quality gaps, as
two models fail differently -- and each reports what its lens finds. A fresh reviewer every
round holds what they report to the repository: an invented gap is dropped, a duplicated gap
is dropped, and every drop goes back to the auditor that reported it as the reason to report
again.

It ends when the last round's review leaves nothing dropped, or `rounds` run out; a turn that
fails ends it with that failure, and the budget's `BudgetExceeded` ends it when the budget is
spent. `--resume` picks up the reports and the last review where the run stopped.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import re
from typing import Literal, NamedTuple

import pydantic
from pydantic import Field

from hmz.flows import (
    Agent,
    AgentCollection,
    BashEnvMixin,
    Budget,
    BudgetExceeded,
    EnvCollection,
    EnvFileNotFound,
    FilesEnvMixin,
    FlowContext,
    FlowParams,
    LocalEnv,
    OutputSchemaError,
    Permission,
    flow,
)

#: The auditors, coverage first: what a merged gap list is numbered from.
AUDITORS = ("coverage_auditor", "quality_auditor")

#: What each auditor is there to find, said in its prompt.
LENSES = {
    "coverage_auditor": (
        "Coverage gaps: paths, branches and functions that no test exercises at all."
    ),
    "quality_auditor": (
        "Quality gaps: tests that exist but assert too little, and edge or error paths "
        "that no test case reaches."
    ),
}

#: A line number on the end of an `evidence` item, which the path check leaves off.
LINED = re.compile(r":\d+$")


class Gap(pydantic.BaseModel):
    """One test gap, as an auditor reports it. The descriptions are the instruction."""

    model_config = {"extra": "forbid"}

    area: str = Field(description="The module, file or feature this gap is about.")
    risk: int = Field(
        ge=1, le=5, description="How much this gap endangers the project: 1 safe, 5 risky."
    )
    missing: list[str] = Field(
        description="The test cases missing, each one specific about input, state and "
        "the expectation it would hold."
    )
    suggestion: str = Field(
        description="A sketch of the test to add: a name, and one line of what it asserts."
    )
    evidence: list[str] = Field(
        description="Where the repository bears this gap out, as src/checkout.py:120. "
        "Only real paths: every one is checked against the workdir before a reviewer sees "
        "the gap, and one invented path drops the gap."
    )


class GapReport(pydantic.BaseModel):
    """What one auditor's round comes to."""

    model_config = {"extra": "forbid"}

    summary: str = Field(description="This lens's overall reading of the tests, in two or three sentences.")
    covered_well: list[str] = Field(
        description="What this lens found well covered, each a module or feature in a few words."
    )
    gaps: list[Gap] = Field(description="The gaps this lens found, most important first.")


class Judgement(pydantic.BaseModel):
    """What the reviewer decides about one gap of the merged list."""

    model_config = {"extra": "forbid"}

    gap_index: int = Field(description="The gap's number in the list as given, from 0.")
    verdict: Literal["kept", "dropped"]
    reason: str = Field(
        "",
        description="For a dropped gap, why the repository does not bear it out: written "
        "for the auditor that reported it, passed on word for word, nothing left to infer. "
        "For a duplicated gap, say 'duplicate of #k' naming the kept item. Empty for a kept "
        "gap.",
    )
    revised: Gap | None = Field(
        None,
        description="For a kept gap, the gap as it should stand -- fields you corrected. "
        "None where it stands as reported.",
    )


class Review(pydantic.BaseModel):
    """What one review round comes to: a verdict on every gap, each index exactly once."""

    model_config = {"extra": "forbid"}

    judgements: list[Judgement] = Field(description="One judgement per gap, every index covered.")


class Drop(pydantic.BaseModel):
    """A gap that did not stand, and why."""

    source: Literal["coverage_auditor", "quality_auditor"]
    gap: Gap
    reason: str


class Found(pydantic.BaseModel):
    """A gap that stood, and whose lens found it."""

    source: Literal["coverage_auditor", "quality_auditor"]
    gap: Gap


class TestRun(pydantic.BaseModel):
    """The one fact this audit rests on: the project's own test run."""

    command: str
    returncode: int
    tail: str


class Report(pydantic.BaseModel):
    """The audit's result: what stood, what did not, and the test run it rests on."""

    summary: str
    covered_well: list[str]
    gaps: list[Found]
    dropped: list[Drop]
    test: TestRun


class Params(FlowParams):
    """What the caller may set: the test command, the rounds, the report, and turn quotas."""

    test_command: str = Field(
        default="uv run pytest -q",
        description="The test or coverage command to run in the workspace, as bash -c takes it. "
        "A non-zero exit does not stop the audit.",
    )
    rounds: int = Field(
        default=2, ge=1, description="How many times the auditors and the reviewer go around."
    )
    report_path: str = Field(
        default="test-audit.md",
        description="Where to write the markdown report in the workspace; empty writes none.",
    )
    coverage_auditor_duration: float | None = Field(
        default=None, ge=0, description="Seconds one turn of the coverage auditor may run for."
    )
    coverage_auditor_cost: float | None = Field(
        default=None, ge=0, description="USD one turn of the coverage auditor may spend."
    )
    coverage_auditor_output_tokens: int | None = Field(
        default=None, ge=0, description="Tokens one turn of the coverage auditor may write."
    )
    quality_auditor_duration: float | None = Field(
        default=None, ge=0, description="Seconds one turn of the quality auditor may run for."
    )
    quality_auditor_cost: float | None = Field(
        default=None, ge=0, description="USD one turn of the quality auditor may spend."
    )
    quality_auditor_output_tokens: int | None = Field(
        default=None, ge=0, description="Tokens one turn of the quality auditor may write."
    )
    reviewer_duration: float | None = Field(
        default=None, ge=0, description="Seconds one turn of the reviewer may run for."
    )
    reviewer_cost: float | None = Field(
        default=None, ge=0, description="USD one turn of the reviewer may spend."
    )
    reviewer_output_tokens: int | None = Field(
        default=None, ge=0, description="Tokens one turn of the reviewer may write."
    )


class Auditor(Agent):
    """One lens of the audit, kept from changing anything."""

    permission = Permission("read-only")
    _skills = ("audit-notes",)


class Reviewer(Agent):
    """A fresh reader of every round, kept from changing anything."""

    permission = Permission("read-only")
    _skills = ("review-notes",)


class Agents(AgentCollection):
    """The two that report and the one that decides."""

    coverage_auditor: Auditor
    quality_auditor: Auditor
    reviewer: Reviewer


class Workspace(LocalEnv, BashEnvMixin, FilesEnvMixin):
    """Where the tests run and the report lands."""


class Envs(EnvCollection):
    """Where both work: the workspace the run was started in."""

    workspace: Workspace


AUDIT = """You are a meticulous test auditor, running in the working directory of a project \
whose test suite has just been run. Read the source and its tests with shell tools (cat, ls, \
find, git diff and the like) and report where the tests fall short.

Your lens for this audit: {lens}

The task you were given:
<task>
{task}
</task>

The test command that was run for you, and the tail of its output. It is a fact of this run, \
not a claim of anyone's:
<test_output>
{output}
</test_output>

Report the gaps as the schema asks. A gap the repository does not bear out is worse than no \
gap: every claim you make must cite a real file or line in `evidence`, and the paths are \
checked. Leave nothing to be inferred."""

REVISION = """A reviewer has read the gaps you reported and dropped some of them. Below is its \
verdict on every dropped item of yours, word for word. Report again as a fresh GapReport: \
drop what it disproved, revise what it left standing badly, keep what stood, and add anything \
this pushes you to look at again.

<review>
{review}
</review>"""

REVIEW = """You are a meticulous reviewer of a test audit, running in the working directory \
the audit was taken of. Read the repository and hold every gap below to what the files show. \
Be vigilant: treat invented gaps -- ones the repository does not bear out -- as the thing you \
are most there to catch. Drop any gap that duplicates another: keep the better-stated one and \
drop the other with the reason "duplicate of #k", naming the kept item's index.

The task that was audited:
<task>
{task}
</task>

The test command's output tail, as fact:
<test_output>
{output}
</test_output>

Every gap the auditors reported, numbered from 0. Judge each one by its index:
<gaps>
{gaps}
</gaps>"""

PICKED_UP = """Work in this repository is already under way: an earlier run of this audit here \
was stopped before it finished. What carries over is the repository and the reports and the \
review below, not the sessions that made them.

{body}"""


class _Item(NamedTuple):
    """One gap of a merged list: whose it is, where in its report, and the gap itself."""

    source: str
    at: int
    gap: Gap


def _quota(params: Params, role: str) -> Budget | None:
    """The budget one turn of `role` is held to, cut off at once; None for no quota."""
    duration = getattr(params, f"{role}_duration")
    cost = getattr(params, f"{role}_cost")
    tokens = getattr(params, f"{role}_output_tokens")
    if duration is None and cost is None and tokens is None:
        return None
    return Budget(
        duration=None if duration is None else datetime.timedelta(seconds=duration),
        cost=cost,
        output_tokens=tokens,
        graceful=False,
    )


async def _once(
    agent: Agent,
    prompt: str,
    *,
    session: object,
    env: Workspace,
    schema: type,
    budget: Budget | None,
) -> object | None:
    """One typed turn, as its answer or None where it answered out of shape or ran out.

    A turn cut off by its own quota is an answer that did not come, not the end of the run:
    only the epic's own budget ends that, as `BudgetExceeded` of something above this turn.
    """
    try:
        return await agent.run(  # pyright: ignore[reportUnknownMemberType]
            prompt, session=session, env=env, output_schema=schema, budget=budget  # pyright: ignore[reportUnknownArgumentType]
        )
    except BudgetExceeded as error:
        if not error.own:
            raise
        return None
    except OutputSchemaError:
        return None


async def _answered(
    agent: Agent,
    prompt: str,
    *,
    session: object,
    env: Workspace,
    schema: type,
    budget: Budget | None,
) -> object | None:
    """A typed answer, asked at most three times; None where none came back in shape."""
    for _ in range(3):
        said = await _once(agent, prompt, session=session, env=env, schema=schema, budget=budget)
        if said is not None:
            return said
    return None


async def _tests(workspace: Workspace, params: Params) -> TestRun:
    """The project's own test run: the one fact this audit rests on."""
    returncode, stdout, stderr = await workspace.shell(params.test_command)
    out = f"{stdout}\n{stderr}".strip()
    return TestRun(
        command=params.test_command,
        returncode=returncode,
        tail="\n".join(out.splitlines()[-200:]),
    )


async def _merged(
    reports: dict[str, GapReport], workspace: Workspace
) -> tuple[list[_Item], list[Drop]]:
    """The two reports as one numbered list, and the gaps whose evidence names no file.

    The evidence check is mechanical and takes no model: a gap citing a path the workdir
    does not hold is an invented gap, dropped before a reviewer spends a turn on it.
    """
    tagged: list[_Item] = []
    dropped: list[Drop] = []
    for role in AUDITORS:
        report = reports.get(role)
        if report is None:
            continue
        for at, gap in enumerate(report.gaps):
            missing: list[str] = []
            for item in gap.evidence:
                try:
                    await workspace.read(LINED.sub("", item.strip()))
                except EnvFileNotFound:
                    missing.append(item)
            if missing:
                dropped.append(
                    Drop(
                        source=role,  # pyright: ignore[reportArgumentType]
                        gap=gap,
                        reason=f"evidence path missing: {', '.join(missing)}",
                    )
                )
            else:
                tagged.append(_Item(source=role, at=at, gap=gap))
    return tagged, dropped


def _covers(review: Review, count: int) -> bool:
    """Whether the review judged every gap of a list of `count`, each index exactly once."""
    return sorted(judgement.gap_index for judgement in review.judgements) == list(range(count))


def _judged(
    tagged: list[_Item], review: Review
) -> tuple[list[tuple[_Item, Gap | None]], list[tuple[int, _Item, str]]]:
    """The review as what stands and what does not, in the list's own order."""
    said = {judgement.gap_index: judgement for judgement in review.judgements}
    kept: list[tuple[_Item, Gap | None]] = []
    drops: list[tuple[int, _Item, str]] = []
    for index, item in enumerate(tagged):
        judgement = said[index]
        if judgement.verdict == "dropped":
            drops.append((index, item, judgement.reason))
        else:
            kept.append((item, judgement.revised))
    return kept, drops


def _remember(gone: list[Drop], drop: Drop, state: object) -> None:
    """A drop the report will carry: once per gap, written to the state as it is made."""
    if any(old.source == drop.source and old.gap == drop.gap for old in gone):
        return
    gone.append(drop)
    state["gone"] = [one.model_dump(mode="json") for one in gone]  # pyright: ignore[reportGeneralTypeIssues]


def _markdown(task: str, report: Report) -> str:
    """The report as markdown: what stood, what did not, and the test run under it."""
    lines = [
        f"# Test audit: {task}",
        "",
        f"- Test command: `{report.test.command}` (exit code {report.test.returncode})",
        f"- Summary: {report.summary}",
        "",
        "## Well covered",
    ]
    lines += [f"- {one}" for one in report.covered_well] or ["- (nothing said)"]
    lines += [
        "",
        "## Gaps (by risk)",
        "",
        "| risk | lens | area | missing | suggestion | evidence |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    lines += [
        "| {risk} | {lens} | {area} | {missing} | {suggestion} | {evidence} |".format(
            risk=found.gap.risk,
            lens="coverage" if found.source == "coverage_auditor" else "quality",
            area=found.gap.area,
            missing="; ".join(found.gap.missing),
            suggestion=found.gap.suggestion,
            evidence=", ".join(found.gap.evidence),
        )
        for found in report.gaps
    ] or ["| | | (none stand) | | | |"]
    lines += ["", "## Disproved (not counted)"]
    lines += [f"- {drop.source} {drop.gap.area}: {drop.reason}" for drop in report.dropped] or ["- (none)"]
    lines += ["", "## Test output tail", "```text", report.test.tail, "```", ""]
    return "\n".join(lines)


@flow(agents=Agents, envs=Envs, params=Params, resumable=True)
async def test_audit(
    task: str, *, agents: Agents, envs: Envs, params: Params, ctx: FlowContext
) -> Report:
    """Two auditors find the test gaps; a fresh reviewer weeds out the false ones."""
    state = ctx.state
    assert state is not None
    workspace = envs["workspace"]
    quotas = {role: _quota(params, role) for role in (*AUDITORS, "reviewer")}
    test = await _tests(workspace, params)
    sessions = {role: await agents[role].spawn() for role in AUDITORS}

    reports: dict[str, GapReport] = {}
    feedback: list[dict[str, object]] = []
    reviews = 0
    gone: list[Drop] = []
    picked_up = "reports" in state
    if picked_up:
        # A previous run was stopped here: its reports and its last review carry over.
        reports = {
            role: GapReport.model_validate(dump) for role, dump in state["reports"].items()
        }
        feedback = list(state["dropped"])
        reviews = int(state["reviews"])
        gone = [Drop.model_validate(dump) for dump in state["gone"]]
    else:
        said = await asyncio.gather(
            *(
                _answered(
                    agents[role],
                    AUDIT.format(lens=LENSES[role], task=task, output=test.tail),
                    session=sessions[role],
                    env=workspace,
                    schema=GapReport,
                    budget=quotas[role],
                )
                for role in AUDITORS
            )
        )
        reports = {
            role: report
            for role, report in zip(AUDITORS, said, strict=True)
            if isinstance(report, GapReport)
        }
        if not reports:
            raise RuntimeError("neither auditor answered with a gap report")
        state["reports"] = {
            role: report.model_dump(mode="json") for role, report in reports.items()
        }
        state["dropped"] = []
        state["reviews"] = 0
        state["gone"] = []

    kept: list[tuple[_Item, Gap | None]] = []
    drops: list[tuple[int, _Item, str]] = []
    unchecked = False
    while True:
        if feedback:
            # What the review dropped goes back to the auditor that reported it, word for word.
            for role in AUDITORS:
                mine = [one for one in feedback if one["source"] == role]
                if not mine:
                    continue
                prompt = REVISION.format(review=json.dumps(mine, indent=2, ensure_ascii=False))
                if picked_up:
                    prompt = PICKED_UP.format(body=prompt)
                revised = await _answered(
                    agents[role],
                    prompt,
                    session=sessions[role],
                    env=workspace,
                    schema=GapReport,
                    budget=quotas[role],
                )
                if isinstance(revised, GapReport):
                    reports[role] = revised
                else:
                    # Nothing came back in shape: the review's drops stay dropped.
                    gone_at = {int(one["at"]) for one in mine}
                    standing = [
                        gap for at, gap in enumerate(reports[role].gaps) if at not in gone_at
                    ]
                    reports[role] = reports[role].model_copy(update={"gaps": standing})
            feedback = []
            state["reports"] = {
                role: report.model_dump(mode="json") for role, report in reports.items()
            }
            state["dropped"] = []
        tagged, mech = await _merged(reports, workspace)
        for drop in mech:
            _remember(gone, drop, state)
        if not tagged:
            kept, drops = [], []
            break
        review = await _reviewed(tagged, task, test, agents, params, workspace)
        if review is None:
            unchecked = True
            kept = [(item, None) for item in tagged]
            drops = []
            break
        kept, drops = _judged(tagged, review)
        reviews += 1
        state["reviews"] = reviews
        for _, item, reason in drops:
            _remember(gone, Drop(source=item.source, gap=item.gap, reason=reason), state)  # pyright: ignore[reportArgumentType]
        if not drops or reviews >= params.rounds:
            break
        feedback = [
            {
                "source": item.source,
                "at": item.at,
                "index": index,
                "gap": item.gap.model_dump(mode="json"),
                "reason": reason,
            }
            for index, item, reason in drops
        ]
        state["dropped"] = feedback

    final = [
        Found(source=item.source, gap=revised if revised is not None else item.gap)  # pyright: ignore[reportArgumentType]
        for item, revised in kept
    ]
    final.sort(key=lambda found: -found.gap.risk)
    # A gap that came back and stood after all is not one the report counts as dropped.
    dropped = [
        drop
        for drop in gone
        if not any(one.source == drop.source and one.gap == drop.gap for one in final)
    ]
    report = Report(
        summary=". ".join(
            [
                *(
                    f"{role} says: {reports[role].summary}"
                    if role in reports
                    else f"{role} answered nothing usable"
                    for role in AUDITORS
                ),
                *(
                    ["the reviewer's answers did not fit; every gap is kept unchecked"]
                    if unchecked
                    else []
                ),
                f"{len(final)} gaps stand, {len(dropped)} dropped",
            ]
        )
        + ".",
        covered_well=[
            one for role in AUDITORS if role in reports for one in reports[role].covered_well
        ],
        gaps=final,
        dropped=dropped,
        test=test,
    )
    if params.report_path:
        await workspace.write(params.report_path, _markdown(task, report).encode())
    for key in ("reports", "dropped", "reviews", "gone"):
        if key in state:
            del state[key]
    print(report.summary)
    return report


async def _reviewed(
    tagged: list[_Item],
    task: str,
    test: TestRun,
    agents: Agents,
    params: Params,
    workspace: Workspace,
) -> Review | None:
    """One round's review, of a fresh session; None where no answer fit three times.

    An answer that does not judge every index exactly once is an answer that did not fit.
    """
    prompt = REVIEW.format(
        task=task,
        output=test.tail,
        gaps=json.dumps(
            [{"index": index, "gap": item.gap.model_dump(mode="json")} for index, item in enumerate(tagged)],
            indent=2,
            ensure_ascii=False,
        ),
    )
    session = await agents["reviewer"].spawn()
    for _ in range(3):
        said = await _once(
            agents["reviewer"],
            prompt,
            session=session,
            env=workspace,
            schema=Review,
            budget=_quota(params, "reviewer"),
        )
        if isinstance(said, Review) and _covers(said, len(tagged)):
            return said
    return None
