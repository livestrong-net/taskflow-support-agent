"""Eval runner: executes test cases against the live agent API and scores results.

Usage:
    PYTHONPATH=src python evals/runner.py [--base-url http://localhost:8000] [--output evals/results]
"""

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from metrics import score_test_case

EVALS_DIR = Path(__file__).parent
TEST_CASES_PATH = EVALS_DIR / "test_cases.json"
DEFAULT_RESULTS_DIR = EVALS_DIR / "results"


def run_single_test(
    client: httpx.Client, test_case: dict, base_url: str
) -> dict:
    """Run a single test case (possibly multi-turn) and return raw results."""
    session_id = None
    all_tool_calls: list[str] = []
    turn_results = []

    for i, turn in enumerate(test_case["turns"]):
        payload = {"message": turn["message"]}
        if session_id:
            payload["session_id"] = session_id

        start = time.monotonic()
        try:
            resp = client.post(f"{base_url}/chat", json=payload, timeout=90)
            elapsed_ms = round((time.monotonic() - start) * 1000)
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            elapsed_ms = round((time.monotonic() - start) * 1000)
            turn_results.append({
                "turn": i + 1,
                "message": turn["message"],
                "response": f"ERROR: {e}",
                "tool_calls": [],
                "latency_ms": elapsed_ms,
                "error": True,
            })
            continue

        session_id = data.get("session_id")
        tool_calls = data.get("tool_calls_made", [])
        all_tool_calls.extend(tool_calls)

        turn_results.append({
            "turn": i + 1,
            "message": turn["message"],
            "response": data["response"],
            "tool_calls": tool_calls,
            "session_id": session_id,
            "latency_ms": elapsed_ms,
            "error": False,
        })

    # For scoring, use the final turn's response and tool calls
    final_turn = turn_results[-1] if turn_results else {}
    final_response = final_turn.get("response", "")

    # For multi-turn, use all_tool_calls for overall scoring,
    # but final turn's tools for tools_used_final_turn check
    scoring_tools = all_tool_calls
    if "tools_used_final_turn" in test_case["expected"]:
        scoring_tools = final_turn.get("tool_calls", [])

    return {
        "test_id": test_case["id"],
        "test_name": test_case["name"],
        "category": test_case["category"],
        "description": test_case["description"],
        "turns": turn_results,
        "final_response": final_response,
        "all_tool_calls": all_tool_calls,
        "scoring_tool_calls": scoring_tools,
    }


def run_eval_suite(base_url: str, output_dir: Path) -> dict:
    """Run all test cases and produce a scored report."""
    test_cases = json.loads(TEST_CASES_PATH.read_text())
    output_dir.mkdir(parents=True, exist_ok=True)

    results = []
    totals = {"task_completion": 0, "hallucination": 0, "graceful_failure": 0, "overall": 0}
    category_scores: dict[str, list[float]] = {}

    print(f"\n{'='*70}")
    print(f"  TaskFlow Support Agent — Eval Suite")
    print(f"  {len(test_cases)} test cases | {base_url}")
    print(f"{'='*70}\n")

    client = httpx.Client()

    for i, tc in enumerate(test_cases):
        print(f"[{i+1}/{len(test_cases)}] {tc['name']}...", end=" ", flush=True)

        raw = run_single_test(client, tc, base_url)
        scores = score_test_case(
            raw["final_response"],
            raw["scoring_tool_calls"],
            tc["expected"],
            tc["category"],
        )

        result = {**raw, "scores": scores}
        results.append(result)

        # Accumulate
        for metric in ["task_completion", "hallucination", "graceful_failure", "overall"]:
            totals[metric] += scores[metric] if isinstance(scores[metric], (int, float)) else scores[metric]["score"]

        cat = tc["category"]
        category_scores.setdefault(cat, []).append(scores["overall"])

        # Print inline
        overall = scores["overall"]
        status = "PASS" if overall >= 0.8 else "WARN" if overall >= 0.5 else "FAIL"
        latency = sum(t["latency_ms"] for t in raw["turns"])
        print(f"{status} ({overall:.2f}) [{latency}ms]")

        # Print failure reasons
        for metric_name in ["task_completion", "hallucination", "graceful_failure"]:
            m = scores[metric_name]
            if m["score"] < 1.0:
                print(f"    ↳ {metric_name}: {m['score']:.2f} — {m['reason']}")

    client.close()

    # Summary
    n = len(test_cases)
    summary = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "base_url": base_url,
        "total_tests": n,
        "averages": {k: round(v / n, 3) for k, v in totals.items()},
        "category_averages": {
            cat: round(sum(scores) / len(scores), 3)
            for cat, scores in category_scores.items()
        },
        "pass_rate": round(sum(1 for r in results if r["scores"]["overall"] >= 0.8) / n, 3),
        "results": results,
    }

    # Print summary
    print(f"\n{'='*70}")
    print(f"  RESULTS SUMMARY")
    print(f"{'='*70}")
    print(f"  Pass rate (≥0.8):       {summary['pass_rate']*100:.0f}%")
    print(f"  Task completion (avg):  {summary['averages']['task_completion']:.3f}")
    print(f"  Hallucination (avg):    {summary['averages']['hallucination']:.3f}")
    print(f"  Graceful failure (avg): {summary['averages']['graceful_failure']:.3f}")
    print(f"  Overall (avg):          {summary['averages']['overall']:.3f}")
    print()
    for cat, avg in summary["category_averages"].items():
        print(f"  [{cat}] avg: {avg:.3f}")
    print(f"{'='*70}\n")

    # Save
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = output_dir / f"eval_{timestamp}.json"
    report_path.write_text(json.dumps(summary, indent=2, default=str))
    print(f"Full report saved to: {report_path}")

    # Also save a latest symlink / copy
    latest_path = output_dir / "eval_latest.json"
    latest_path.write_text(json.dumps(summary, indent=2, default=str))

    return summary


def main():
    parser = argparse.ArgumentParser(description="Run eval suite against TaskFlow agent")
    parser.add_argument("--base-url", default="http://localhost:8000", help="Agent API base URL")
    parser.add_argument("--output", default=str(DEFAULT_RESULTS_DIR), help="Output directory for results")
    args = parser.parse_args()

    summary = run_eval_suite(args.base_url, Path(args.output))

    # Exit with non-zero if pass rate < 70%
    if summary["pass_rate"] < 0.7:
        print("FAIL: Pass rate below 70%")
        sys.exit(1)


if __name__ == "__main__":
    main()
