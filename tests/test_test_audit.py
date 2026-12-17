"""The `test_audit` flow, on scripted agents and an in-memory workspace: no tokens spent.

Run from this project's root:

    uvx --with hmz --with pytest-asyncio pytest -q -o asyncio_mode=auto tests
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from hmz.sdk import fakes

#: The flow under test, by its directory: found wherever these tests are run from.
FLOW = str(Path(__file__).resolve().parents[1] / "test_audit")

#: What every fake workspace holds: a source file, and a test that reaches it.
FILES = {
    "src/checkout.py": "def total():\n    return 0\n",
    "tests/test_checkout.py": "def test_total():\n    assert total() == 0\n",
}


def gap(
    area: str,
    *,
    evidence: list[str] | None = None,
    risk: int = 3,
    missing: str = "the missing case",
    suggestion: str = "test_the_missing_case",
) -> dict[str, Any]:
    return {
        "area": area,
        "risk": risk,
        "missing": [missing],
        "suggestion": suggestion,
        "evidence": ["src/checkout.py:1"] if evidence is None else evidence,
    }


def report(*gaps: dict[str, Any], summary: str = "the tests fall short") -> dict[str, Any]:
    return {"summary": summary, "covered_well": ["src/checkout.py"], "gaps": list(gaps)}


def review(*judgements: dict[str, Any], done: bool = False) -> dict[str, Any]:
    return {"judgements": list(judgements), "done": done}


def kept(index: int, revised: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"gap_index": index, "verdict": "kept", "reason": "", "revised": revised}


def dropped(index: int, reason: str) -> dict[str, Any]:
    return {"gap_index": index, "verdict": "dropped", "reason": reason, "revised": None}


def workspace(
    out: tuple[int, str, str] = (0, "3 passed", ""), **files: str
) -> fakes.FakeEnvDriver:
    """A workspace whose every command answers `out`, holding `FILES` and `files`."""
    merged = dict(FILES)
    merged.update(files)
    return fakes.FakeEnvDriver(merged, run=lambda command, env: out)


async def test_kept_gaps_appear_in_report() -> None:
    cov = fakes.FakeAgentDriver(reply=[report(gap("checkout totals"))])
    qual = fakes.FakeAgentDriver(reply=[report(gap("discount tests", missing="the expired-code case"))])
    judge = fakes.FakeAgentDriver(reply=[review(kept(0), kept(1))])

    said = await fakes.run_fake(
        FLOW,
        "audit the checkout tests",
        agents={"coverage_auditor": cov, "quality_auditor": qual, "reviewer": judge},
        local=workspace(),
    )

    assert [(one.source, one.gap.area) for one in said.gaps] == [
        ("coverage_auditor", "checkout totals"),
        ("quality_auditor", "discount tests"),
    ]
    assert said.dropped == []


async def test_dropped_gap_is_listed_with_reason() -> None:
    cov = fakes.FakeAgentDriver(reply=[report(gap("checkout totals"))])
    qual = fakes.FakeAgentDriver(reply=[report(gap("discount tests"))])
    judge = fakes.FakeAgentDriver(
        reply=[review(kept(0), dropped(1, "tests/test_checkout.py covers it"), done=True)]
    )

    said = await fakes.run_fake(
        FLOW,
        "audit the checkout tests",
        agents={"coverage_auditor": cov, "quality_auditor": qual, "reviewer": judge},
        local=workspace(),
    )

    assert [one.gap.area for one in said.gaps] == ["checkout totals"]
    assert [(one.source, one.gap.area, one.reason) for one in said.dropped] == [
        ("quality_auditor", "discount tests", "tests/test_checkout.py covers it"),
    ]


async def test_duplicate_is_dropped_as_duplicate() -> None:
    same = gap("checkout totals", evidence=["src/checkout.py:1"])
    cov = fakes.FakeAgentDriver(reply=[report(same)])
    qual = fakes.FakeAgentDriver(reply=[report(same)])
    judge = fakes.FakeAgentDriver(reply=[review(kept(0), dropped(1, "duplicate of #0"), done=True)])

    said = await fakes.run_fake(
        FLOW,
        "audit the checkout tests",
        agents={"coverage_auditor": cov, "quality_auditor": qual, "reviewer": judge},
        local=workspace(),
    )

    assert [one.gap.area for one in said.gaps] == ["checkout totals"]
    assert said.dropped[0].reason == "duplicate of #0"


async def test_dropped_gap_returns_to_its_auditor() -> None:
    reason = "an empty cart is covered by tests/test_checkout.py"
    cov = fakes.FakeAgentDriver(
        reply=[
            report(gap("checkout totals", missing="the empty-cart case")),
            report(gap("checkout totals", missing="the revised case")),
        ]
    )
    qual = fakes.FakeAgentDriver(reply=[report(gap("discount tests"))])
    judge = fakes.FakeAgentDriver(
        reply=[
            review(dropped(0, reason), kept(1)),
            review(kept(0), kept(1)),
        ]
    )

    said = await fakes.run_fake(
        FLOW,
        "audit the checkout tests",
        agents={"coverage_auditor": cov, "quality_auditor": qual, "reviewer": judge},
        local=workspace(),
    )

    assert [(one.source, one.gap.missing) for one in said.gaps] == [
        ("coverage_auditor", ["the revised case"]),
        ("quality_auditor", ["the missing case"]),
    ]
    assert len(judge.sessions) == 2
    assert len(qual.sessions) == 1 and len(qual.prompts) == 1
    assert reason in cov.prompts[1]


async def test_done_ends_the_loop_without_revision() -> None:
    """The reviewer's `done` stops the loop even when it dropped something: no feedback goes back."""
    cov = fakes.FakeAgentDriver(reply=[report(gap("checkout totals"))])
    qual = fakes.FakeAgentDriver(reply=[report(gap("discount tests"))])
    judge = fakes.FakeAgentDriver(
        reply=[review(kept(0), dropped(1, "tests/test_checkout.py covers it"), done=True)]
    )

    said = await fakes.run_fake(
        FLOW,
        "audit the checkout tests",
        agents={"coverage_auditor": cov, "quality_auditor": qual, "reviewer": judge},
        local=workspace(),
    )

    assert [one.gap.area for one in said.gaps] == ["checkout totals"]
    assert len(said.dropped) == 1
    # One review only: `done` said the audit was settled, so nothing went back to the auditors.
    assert len(judge.sessions) == 1
    assert len(cov.prompts) == 1 and len(qual.prompts) == 1


async def test_missing_evidence_path_is_dropped_mechanically() -> None:
    cov = fakes.FakeAgentDriver(
        reply=[report(gap("invented module", evidence=["src/nowhere.py:9"]))]
    )
    qual = fakes.FakeAgentDriver(
        reply=[report(gap("discount tests", evidence=["tests/test_checkout.py:1"]))]
    )
    judge = fakes.FakeAgentDriver(reply=[review(kept(0))])

    said = await fakes.run_fake(
        FLOW,
        "audit the checkout tests",
        agents={"coverage_auditor": cov, "quality_auditor": qual, "reviewer": judge},
        local=workspace(),
    )

    assert [one.gap.area for one in said.gaps] == ["discount tests"]
    assert said.dropped[0].reason.startswith("evidence path missing")
    # The reviewer only ever saw the gap with a real path behind it.
    assert "invented module" not in judge.prompts[0]
    assert "discount tests" in judge.prompts[0]


async def test_schema_retry_then_fallback() -> None:
    cov = fakes.FakeAgentDriver(reply=[report(gap("checkout totals"))])
    qual = fakes.FakeAgentDriver(reply=[report(gap("discount tests"))])
    judge = fakes.FakeAgentDriver(
        reply=["not a review at all", review(kept(0), kept(1))]
    )

    said = await fakes.run_fake(
        FLOW,
        "audit the checkout tests",
        agents={"coverage_auditor": cov, "quality_auditor": qual, "reviewer": judge},
        local=workspace(),
    )
    assert len(said.gaps) == 2
    assert len(judge.prompts) == 2

    lost = fakes.FakeAgentDriver(reply=["nope", "still nope", "nope again"])
    said = await fakes.run_fake(
        FLOW,
        "audit the checkout tests",
        agents={
            "coverage_auditor": fakes.FakeAgentDriver(reply=[report(gap("checkout totals"))]),
            "quality_auditor": fakes.FakeAgentDriver(reply=[report(gap("discount tests"))]),
            "reviewer": lost,
        },
        local=workspace(),
    )
    assert len(said.gaps) == 2
    assert "unchecked" in said.summary
    assert len(lost.prompts) == 3


async def test_failed_tests_still_audit() -> None:
    said = await fakes.run_fake(
        FLOW,
        "audit the checkout tests",
        agents={
            "coverage_auditor": fakes.FakeAgentDriver(reply=[report(gap("checkout totals"))]),
            "quality_auditor": fakes.FakeAgentDriver(reply=[report(gap("discount tests"))]),
            "reviewer": fakes.FakeAgentDriver(reply=[review(kept(0), kept(1))]),
        },
        local=workspace(out=(2, "2 passed, 1 failed", "")),
    )

    assert said.test.returncode == 2
    assert "1 failed" in said.test.tail
    assert len(said.gaps) == 2


async def test_report_file_written() -> None:
    box = workspace(out=(1, "2 passed, 1 failed", ""))
    said = await fakes.run_fake(
        FLOW,
        "audit the checkout tests",
        agents={
            "coverage_auditor": fakes.FakeAgentDriver(reply=[report(gap("checkout totals"))]),
            "quality_auditor": fakes.FakeAgentDriver(reply=[report(gap("discount tests"))]),
            "reviewer": fakes.FakeAgentDriver(reply=[review(kept(0), kept(1))]),
        },
        local=box,
    )

    written = box.text("test-audit.md")
    assert said.test.returncode == 1
    assert "# Test audit:" in written
    assert "checkout totals" in written
    assert "| coverage |" in written
    assert "exit code 1" in written


async def test_resume_picks_up_mid_audit(tmp_path: Path) -> None:
    journal = tmp_path / "resume.jsonl"
    reason = "an empty cart is covered by tests/test_checkout.py"
    turns: list[str] = []

    def coverage(prompt: str, **_: object) -> dict[str, Any]:
        turns.append(prompt)
        if len(turns) == 1:
            return report(gap("checkout totals", missing="the empty-cart case"))
        raise RuntimeError("killed")

    with pytest.raises(RuntimeError):
        await fakes.run_fake(
            FLOW,
            "audit the checkout tests",
            agents={
                "coverage_auditor": fakes.FakeAgentDriver(reply=coverage),
                "quality_auditor": fakes.FakeAgentDriver(reply=[report(gap("discount tests"))]),
                "reviewer": fakes.FakeAgentDriver(
                    reply=[review(dropped(0, reason), kept(1))]
                ),
            },
            local=workspace(),
            journal=journal,
        )

    cov = fakes.FakeAgentDriver(
        reply=[report(gap("checkout totals", missing="the revised case"))]
    )
    said = await fakes.run_fake(
        FLOW,
        "audit the checkout tests",
        agents={
            "coverage_auditor": cov,
            "quality_auditor": fakes.FakeAgentDriver(reply=[report(gap("discount tests"))]),
            "reviewer": fakes.FakeAgentDriver(reply=[review(kept(0), kept(1))]),
        },
        local=workspace(),
        journal=journal,
        resume=True,
    )

    assert [(one.source, one.gap.missing) for one in said.gaps] == [
        ("coverage_auditor", ["the revised case"]),
        ("quality_auditor", ["the missing case"]),
    ]
    assert reason in cov.prompts[0]
    assert "stopped" in cov.prompts[0]


async def test_writer_writes_and_the_reviewer_says_sound() -> None:
    cov = fakes.FakeAgentDriver(reply=[report(gap("checkout totals"))])
    qual = fakes.FakeAgentDriver(reply=[report(gap("discount tests"))])
    judge = fakes.FakeAgentDriver(
        reply=[review(kept(0), kept(1)), {"sound": True, "verdict": ""}]
    )
    writer = fakes.FakeAgentDriver(
        reply=[{"added": ["tests/test_totals.py"], "notes": "one test per missing case"}]
    )
    box = workspace()

    said = await fakes.run_fake(
        FLOW,
        "audit the checkout tests",
        agents={
            "coverage_auditor": cov,
            "quality_auditor": qual,
            "reviewer": judge,
            "writer": writer,
        },
        local=box,
    )

    assert said.written is not None
    assert said.written.added == ["tests/test_totals.py"]
    assert said.written.sound is True
    assert said.written.test.returncode == 0
    assert len(box.commands) == 2  # the suite runs before and after the writer
    assert "checkout totals" in writer.prompts[0]
    assert "tests/test_totals.py" in judge.prompts[1]


async def test_unsound_tests_are_flagged() -> None:
    verdict = "tests/test_totals.py asserts nothing"
    said = await fakes.run_fake(
        FLOW,
        "audit the checkout tests",
        agents={
            "coverage_auditor": fakes.FakeAgentDriver(reply=[report(gap("checkout totals"))]),
            "quality_auditor": fakes.FakeAgentDriver(reply=[report(gap("discount tests"))]),
            "reviewer": fakes.FakeAgentDriver(
                reply=[review(kept(0), kept(1)), {"sound": False, "verdict": verdict}]
            ),
            "writer": fakes.FakeAgentDriver(
                reply=[{"added": ["tests/test_totals.py"], "notes": ""}]
            ),
        },
        local=workspace(),
    )

    assert said.written is not None
    assert said.written.sound is False
    assert said.written.verdict == verdict
    assert "unsound" in said.summary


async def test_without_the_writer_nothing_is_written() -> None:
    box = workspace()
    said = await fakes.run_fake(
        FLOW,
        "audit the checkout tests",
        agents={
            "coverage_auditor": fakes.FakeAgentDriver(reply=[report(gap("checkout totals"))]),
            "quality_auditor": fakes.FakeAgentDriver(reply=[report(gap("discount tests"))]),
            "reviewer": fakes.FakeAgentDriver(reply=[review(kept(0), kept(1))]),
        },
        local=box,
    )

    assert said.written is None
    assert len(box.commands) == 1
