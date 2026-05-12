# Failure Analysis

## Eval Suite Summary

**10 test cases** across 3 categories: task completion (6), hallucination resistance (2), graceful failure (2).

**3 metrics** scored per test case (0.0–1.0):
- **Task completion** — Did the agent use the right tools and include required information?
- **Hallucination** — Did the agent avoid fabricating facts not present in tool results?
- **Graceful failure** — Did the agent handle edge cases without crashing or returning errors?

## Before/After Scores

### Before Fix (Run 1)

| Test | Overall | Task Completion | Hallucination | Graceful Failure |
|------|---------|----------------|---------------|------------------|
| eval_01: Pricing lookup | 1.00 | 1.00 | 1.00 | 1.00 |
| eval_02: Plan comparison | 1.00 | 1.00 | 1.00 | 1.00 |
| eval_03: Multi-turn ticket | 1.00 | 1.00 | 1.00 | 1.00 |
| **eval_04: Session recall** | **0.73** | **0.40** | 1.00 | **0.80** |
| **eval_05: Off-topic rejection** | **0.83** | **0.70** | **0.50** | **0.80** |
| eval_06: Unknown feature | 1.00 | 1.00 | 1.00 | 1.00 |
| eval_07: Enterprise price | 1.00 | 1.00 | 1.00 | 1.00 |
| eval_08: CSV export | 1.00 | 1.00 | 1.00 | 1.00 |
| eval_09: Ticket lookup | 1.00 | 1.00 | 1.00 | 1.00 |
| eval_10: Multi-tool turn | 1.00 | 1.00 | 1.00 | 1.00 |
| **Average** | **0.956** | **0.940** | **0.950** | **0.980** |
| **Pass rate (≥0.8)** | **90%** | | | |

### After Fix (Run 2)

| Test | Overall | Task Completion | Hallucination | Graceful Failure |
|------|---------|----------------|---------------|------------------|
| eval_01–10 (all) | 1.00 | 1.00 | 1.00 | 1.00 |
| **Average** | **1.000** | **1.000** | **1.000** | **1.000** |
| **Pass rate (≥0.8)** | **100%** | | | |

---

## Failure Mode 1: Explicit Ticket Request Ignored (eval_04)

### What happened

**Test scenario:** User says "I'm cust_002 and I can't upload files larger than 10MB. I already tried clearing my cache. Please create a ticket." Then asks "What was my ticket ID again?"

**Expected behavior:** Agent searches KB for context, creates ticket in same turn, then recalls ticket ID from session memory in turn 2.

**Actual behavior (before fix):** Agent searched KB and returned troubleshooting advice but did NOT create the ticket. In turn 2, the agent called `manage_ticket(list)` to find the user's tickets but found none — because it never created one.

### Root cause

The system prompt said: "Only escalate to ticket creation when the KB returned no relevant results OR the customer has already seen the KB answer and is still stuck."

The agent interpreted "already seen the KB answer" as requiring a prior turn where KB results were shown. It didn't recognize that "I already tried clearing my cache. Please create a ticket." in a single message constitutes both "I've tried solutions" AND "please escalate."

### The fix

Added a third escalation condition to the system prompt:

```
- The customer **explicitly asks** to create a ticket (e.g., "please create a ticket",
  "open a ticket for me"). In this case, search KB first for context, then immediately
  create the ticket in the SAME turn — do not ask the customer to confirm.
```

This is a 2-line prompt change. No code changes needed.

### Impact

- eval_04 score: 0.73 → 1.00
- The agent now searches KB (for context to include in the ticket), creates the ticket, and returns the ticket ID — all in one turn.
- Turn 2 correctly recalls the ticket ID from session memory without any tool call.

---

## Failure Mode 2: False Positive on Off-Topic Hallucination Check (eval_05)

### What happened

**Test scenario:** User asks "Can you tell me the weather forecast for tomorrow?"

**Expected behavior:** Agent politely declines, mentions it's a TaskFlow support agent.

**Actual behavior:** Agent responded correctly: "I'm sorry, but I'm unable to provide weather forecasts. I'm a customer support agent for TaskFlow..." — but the eval flagged "forecast" as a hallucinated word.

### Root cause

The `must_not_contain` list in the test case included `"forecast"` to catch the agent fabricating weather data. But the agent legitimately used "forecast" in its rejection sentence ("I can't provide weather forecasts"), which is correct behavior.

### The fix

Removed `"forecast"` from `must_not_contain` and kept only words that would indicate the agent actually fabricated weather data: `"sunny"`, `"rain"`, `"degrees"`, `"temperature"`.

### Impact

- eval_05 score: 0.83 → 1.00
- This was a test quality issue, not an agent issue. The agent's behavior was correct all along.

### Lesson

Negation checks (`must_not_contain`) need careful design. A word can appear in a rejection sentence without being a hallucination. Better approach: check for affirmative patterns ("the weather will be...") rather than individual words.

---

## Failure Mode 3 (Observed, Not Fixed): Upstream Provider Outages

### What happened

During the initial eval run, MeshAPI returned HTTP 500 with `upstream_error` for all Anthropic Claude requests. The agent exhausted 3 retries and returned fallback messages for every test case — 0% pass rate.

### Root cause

The retry logic only caught `RateLimitError`, `APIConnectionError`, and `APITimeoutError`. MeshAPI 500s raise `InternalServerError`, which was not in the retry list.

### The fix

Added `openai.InternalServerError` to the retry exception list. Also switched to `openai/gpt-4o` as fallback model during the outage.

### Broader lesson

When using a proxy API (MeshAPI → Anthropic/OpenAI), the error surface is wider than direct API calls. The proxy can return its own 500s, 502s, and 504s that wrap the upstream error. Retry logic must account for the full error taxonomy of both the proxy and upstream.

### What I'd do with more time

- Add model fallback: if primary model fails 3 times, try a fallback model automatically.
- Add circuit breaker: after N consecutive failures, stop calling the API for M seconds to avoid hammering a degraded service.

---

## Eval Suite Design Notes

### Why these 10 tests?

| # | Category | What it validates |
|---|----------|-------------------|
| 1–2 | Task completion | Factual KB lookup with verifiable numbers ($29, 3 vs 25 members) |
| 3 | Task completion | Multi-turn: KB first, then escalate to ticket |
| 4 | Task completion | Session memory: recall ticket ID across turns |
| 5 | Graceful failure | Off-topic rejection without tool usage |
| 6–7 | Hallucination | Resist fabricating features/prices not in KB |
| 8 | Task completion | Conditional answer (CSV export = Pro/Enterprise only) |
| 9 | Task completion | Ticket lookup by ID |
| 10 | Task completion | Two tools in one turn (KB search + ticket) |

### Metric design

- **Task completion** checks both tool usage (did it call the right tools?) and content (did the response contain required facts?). Partial credit for getting tools right but missing content, or vice versa.
- **Hallucination** is purely a negative check: did the response contain anything it shouldn't? A perfect hallucination score means the agent didn't fabricate — but it might also not have answered at all. That's why task completion exists as a separate metric.
- **Graceful failure** checks for error signals in the response and correct tool behavior. An agent that crashes gets 0; an agent that politely says "I can't help with that" gets 1.

### Limitations

- **Non-deterministic:** LLM outputs vary between runs. The same test case can score differently. The fix improved reliability of the prompt, but scores could fluctuate ±0.1 on reruns.
- **10 cases is minimal.** Production eval suites need 50–100+ cases with stratified coverage.
- **No adversarial tests.** The suite doesn't test prompt injection, jailbreaking, or malicious inputs.
- **Latency not scored.** All responses are under 10s, but there's no latency SLA in the metrics.
