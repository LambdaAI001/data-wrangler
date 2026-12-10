"""Replies that need no data, and notes on how earlier answers were computed."""

import pytest

from app.agent.history import HistoryMessage, window_start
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


async def test_figures_found_nowhere_send_the_answer_back_once(settings: Settings) -> None:
    # One trivial code run used to switch the check off; now every answer is checked.
    run = Run(
        settings,
        [
            tool_call("run_python", code="print(df_balance.net_worth.sum())"),
            answer("Net worth was NZ$949,278m, up 4.2% on the year before."),
            tool_call("run_python", code="print(round(growth * 100, 1))"),
            answer("Net worth was NZ$949,278m, up 4.1% on the year before."),
        ],
        ExecutionResult(stdout="949278"),
        ExecutionResult(stdout="4.1"),
    )

    outcome = await run.ask()

    assert outcome.reprompted
    sent_back = run.generator.calls[2][-1].text or ""
    assert sent_back.startswith("These figures in your answer appear in no output")
    assert "4.2" in sent_back
    assert "949278" not in sent_back  # printed: not questioned
    assert outcome.answer == "Net worth was NZ$949,278m, up 4.1% on the year before."
    assert outcome.figures.unsupported == []
    first, second = (c["call_id"] for c in outcome.tool_calls)
    assert outcome.figures.sources == {"949278": first, "4.1": second}


async def test_figures_still_unsupported_after_the_second_try_are_recorded(
    settings: Settings,
) -> None:
    run = Run(
        settings,
        [
            tool_call("run_python", code="print(df_balance.net_worth.sum())"),
            answer("Up 4.2%."),
            answer("Up 4.2%, as before."),  # the model insists without computing it
        ],
        ExecutionResult(stdout="949278"),
    )

    outcome = await run.ask()

    assert outcome.reprompted
    assert len(run.generator.calls) == 3  # sent back once, never twice
    assert outcome.figures.unsupported == ["4.2"]
    assert outcome.figures_outside_code == 1


async def test_figure_check_can_record_without_sending_back(settings: Settings) -> None:
    record_only = settings.model_copy(update={"agent_figure_check": "record"})
    run = Run(
        record_only,
        [tool_call("run_python", code="print(1)"), answer("Up 4.2%.")],
        ExecutionResult(stdout="1"),
    )

    outcome = await run.ask()

    assert not outcome.reprompted
    assert outcome.figures.unsupported == ["4.2"]


async def test_scaled_and_percentage_figures_are_traced_to_their_output(
    settings: Settings,
) -> None:
    run = Run(
        settings,
        [
            tool_call("run_python", code="print(total, share)"),
            answer("Revenue was KES 1.23M, 35.3% of it from Nairobi."),
        ],
        ExecutionResult(stdout="1234567 0.35301"),
    )

    outcome = await run.ask()

    assert not outcome.reprompted
    assert set(outcome.figures.sources) == {"1.23", "35.3"}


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


@pytest.mark.parametrize(
    ("count", "window", "start"),
    [
        (5, 20, 0),  # fits
        (20, 20, 0),
        (21, 20, 10),  # jumps by half the window...
        (29, 20, 10),  # ...and stays put while the conversation grows
        (30, 20, 10),
        (31, 20, 20),
        (2, 1, 1),
        (3, 1, 2),
    ],
)
def test_history_window_moves_in_jumps_to_keep_the_prefix_cacheable(
    count: int, window: int, start: int
) -> None:
    assert window_start(count, window) == start
    assert window // 2 <= count - start <= window or count <= window
