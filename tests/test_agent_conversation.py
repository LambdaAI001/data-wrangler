"""Replies that need no data, and notes on how earlier answers were computed."""

import pytest

from app.agent.history import HistoryMessage
from app.agent.prompts import VERIFY_PROMPT
from app.core.config import Settings
from app.executor import ExecutionResult
from tests.fakes import answer, tool_call
from tests.test_agent import Run

pytestmark = pytest.mark.anyio

REGRESSION_CODE = (
    "import statsmodels.formula.api as smf\nfit = smf.ols('price ~ age', df_balance).fit()"
)


def _earlier(output: str = "age 245.31") -> list[HistoryMessage]:
    return [
        HistoryMessage("user", "Build a regression model to predict price."),
        HistoryMessage(
            "assistant",
            "Each year of age adds USD 245.31 to the price.",
            [
                {
                    "tool": "list_datasets",
                    "arguments": {},
                    "output": "df_balance",
                    "is_error": False,
                },
                {
                    "tool": "run_python",
                    "arguments": {"code": "broken("},
                    "output": "SyntaxError",
                    "is_error": True,
                },
                {
                    "tool": "run_python",
                    "arguments": {"code": REGRESSION_CODE},
                    "output": output,
                    "is_error": False,
                },
            ],
        ),
    ]


async def test_thanks_gets_a_direct_reply_without_a_verification_pass(settings: Settings) -> None:
    run = Run(settings, [answer("Glad that helped. Want it broken down by region?")])

    outcome = await run.ask("you're right, thank you", history=_earlier())

    assert len(run.generator.calls) == 1
    assert not outcome.reprompted
    assert not outcome.verified
    assert outcome.tool_calls == []


async def test_rewording_with_figures_already_given_is_accepted(settings: Settings) -> None:
    run = Run(settings, [answer("Put simply: every extra year adds about USD 245.31.")])

    outcome = await run.ask("explain that simply", history=_earlier())

    assert len(run.generator.calls) == 1
    assert not outcome.reprompted


async def test_a_new_figure_without_code_is_sent_back(settings: Settings) -> None:
    run = Run(
        settings,
        [
            answer("A 60-year-old would pay about USD 19,000."),
            tool_call("run_python", code="print(fit.predict({'age': [60]}))"),
            answer("Predicted price at 60: USD 18,764.20."),
        ],
        ExecutionResult(stdout="18764.20"),
    )

    outcome = await run.ask("predict for a 60-year-old", history=_earlier())

    assert outcome.reprompted
    assert outcome.verified
    assert run.generator.calls[1][-1].text == VERIFY_PROMPT


async def test_the_question_carries_notes_on_earlier_code(settings: Settings) -> None:
    run = Run(
        settings, [tool_call("run_python", code="1"), answer("ok")], ExecutionResult(stdout="1")
    )

    await run.ask("now predict for a 60-year-old", history=_earlier())

    asked = run.generator.calls[0][-1].text or ""
    assert asked.startswith("now predict for a 60-year-old")
    assert "How earlier answers in this conversation were computed" in asked
    assert REGRESSION_CODE in asked
    assert "age 245.31" in asked
    assert "broken(" not in asked  # failed runs are left out
    # The transcript itself stays as it was said: no notes inside earlier answers.
    texts = [m.text for m in run.generator.calls[0][1:-1]]
    assert texts == [
        "Build a regression model to predict price.",
        "Each year of age adds USD 245.31 to the price.",
    ]


async def test_notes_can_be_turned_off(settings: Settings) -> None:
    settings = settings.model_copy(update={"agent_earlier_work_answers": 0})
    run = Run(
        settings, [tool_call("run_python", code="1"), answer("ok")], ExecutionResult(stdout="1")
    )

    await run.ask("now by month", history=_earlier())

    assert run.generator.calls[0][-1].text == "now by month"


async def test_figures_outside_the_code_output_are_counted_not_enforced(
    settings: Settings,
) -> None:
    run = Run(
        settings,
        [
            tool_call("run_python", code="print(df_balance.net_worth.sum())"),
            answer("Net worth was NZ$949,278m, up 4.2% on the year before."),
        ],
        ExecutionResult(stdout="949278"),
    )

    outcome = await run.ask()

    assert outcome.figures_outside_code == 1  # 4.2 was not printed
    assert not outcome.reprompted
    assert outcome.answer == "Net worth was NZ$949,278m, up 4.2% on the year before."


async def test_figures_from_code_or_conversation_are_not_counted(settings: Settings) -> None:
    run = Run(
        settings,
        [
            tool_call("run_python", code="print(round(df.x.mean(), 2))  # threshold 750"),
            answer("The mean is 61.25, above the 750 threshold you set and the 48 from before."),
        ],
        ExecutionResult(stdout="61.25"),
    )
    history = [HistoryMessage("user", "earlier"), HistoryMessage("assistant", "It was 48.")]

    outcome = await run.ask("And the mean?", history=history)

    assert outcome.figures_outside_code == 0
