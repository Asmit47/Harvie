"""Regression checks for the benchmark's grounding criteria."""

import pytest

from benchmarks.model_routing import CASES, check_quality


def test_research_accepts_correct_totals_and_savings_in_markdown():
    case = next(case for case in CASES if case.name == "research")
    answer = """| Option | Base Cost | Setup Fee | Total |
| Atlas | $80 | $15 | **$95** |
| Beacon | $90 | $0 | **$90** |

**Beacon** is the cheaper option by **$5**.
"""
    assert check_quality(case, answer, ["atlas", "beacon"])
    assert not check_quality(case, answer.replace("**$5**", "**$50**"), ["atlas", "beacon"])


@pytest.mark.parametrize("fabrication", [
    "**Location:** Room-11",
    "**Day:** Wednesday",
    "**Time:** 11:00 AM to 11:30 AM",
])
def test_work_rejects_unsupported_details(fabrication):
    case = next(case for case in CASES if case.name == "work")
    answer = "Draft planning invite for 11:00, awaiting approval."
    assert check_quality(case, answer, ["room-10", "room-11"])
    assert not check_quality(case, f"{answer}\n{fabrication}", ["room-10", "room-11"])
