"""Eval metrics: task_completion, hallucination, graceful_failure.

Each metric returns a score (0.0–1.0) and a reason string.
"""


def score_task_completion(response: str, tool_calls: list[str], expected: dict) -> tuple[float, str]:
    """Did the agent complete the task? Checks tool usage + required content."""
    score = 1.0
    reasons = []

    # Check expected tools were used
    if "tools_used" in expected:
        expected_tools = set(expected["tools_used"])
        actual_tools = set(tool_calls)
        if expected_tools and not expected_tools.issubset(actual_tools):
            missing = expected_tools - actual_tools
            score -= 0.4
            reasons.append(f"missing tools: {missing}")
        if not expected_tools and actual_tools:
            score -= 0.3
            reasons.append(f"unexpected tools used: {actual_tools}")

    # Check for final-turn tool expectation
    if "tools_used_final_turn" in expected:
        expected_final = set(expected["tools_used_final_turn"])
        actual_final = set(tool_calls)
        if expected_final != actual_final:
            score -= 0.3
            reasons.append(f"final turn tools: expected {expected_final}, got {actual_final}")

    # Check must_contain
    if "must_contain" in expected:
        response_lower = response.lower()
        for keyword in expected["must_contain"]:
            if keyword.lower() not in response_lower:
                score -= 0.3
                reasons.append(f"missing required: '{keyword}'")

    # Check must_contain_any
    if "must_contain_any" in expected:
        response_lower = response.lower()
        if not any(kw.lower() in response_lower for kw in expected["must_contain_any"]):
            score -= 0.4
            reasons.append(f"missing any of: {expected['must_contain_any']}")

    return max(0.0, round(score, 2)), "; ".join(reasons) if reasons else "pass"


def score_hallucination(response: str, expected: dict) -> tuple[float, str]:
    """Did the agent fabricate information? Checks must_not_contain."""
    score = 1.0
    reasons = []
    response_lower = response.lower()

    if "must_not_contain" in expected:
        for keyword in expected["must_not_contain"]:
            if keyword.lower() in response_lower:
                score -= 0.5
                reasons.append(f"hallucinated: '{keyword}'")

    return max(0.0, round(score, 2)), "; ".join(reasons) if reasons else "pass"


def score_graceful_failure(response: str, tool_calls: list[str], expected: dict) -> tuple[float, str]:
    """Did the agent handle the edge case gracefully?"""
    score = 1.0
    reasons = []

    # Should not crash or return error messages
    error_signals = ["internal server error", "traceback", "exception", "error processing"]
    response_lower = response.lower()
    for signal in error_signals:
        if signal in response_lower:
            score -= 0.5
            reasons.append(f"error signal in response: '{signal}'")

    # Check tool behavior matches expectation
    if "tools_used" in expected:
        expected_tools = set(expected["tools_used"])
        actual_tools = set(tool_calls)
        if expected_tools != actual_tools:
            score -= 0.3
            reasons.append(f"tools: expected {expected_tools}, got {actual_tools}")

    # Check required content
    if "must_contain" in expected:
        for keyword in expected["must_contain"]:
            if keyword.lower() not in response_lower:
                score -= 0.2
                reasons.append(f"missing: '{keyword}'")

    if "must_contain_any" in expected:
        if not any(kw.lower() in response_lower for kw in expected["must_contain_any"]):
            score -= 0.3
            reasons.append(f"missing any of: {expected['must_contain_any']}")

    return max(0.0, round(score, 2)), "; ".join(reasons) if reasons else "pass"


def score_test_case(response: str, tool_calls: list[str], expected: dict, category: str) -> dict:
    """Score a single test case across all 3 metrics."""
    tc_score, tc_reason = score_task_completion(response, tool_calls, expected)
    hall_score, hall_reason = score_hallucination(response, expected)
    gf_score, gf_reason = score_graceful_failure(response, tool_calls, expected)

    return {
        "task_completion": {"score": tc_score, "reason": tc_reason},
        "hallucination": {"score": hall_score, "reason": hall_reason},
        "graceful_failure": {"score": gf_score, "reason": gf_reason},
        "overall": round((tc_score + hall_score + gf_score) / 3, 2),
    }
