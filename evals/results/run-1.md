### run-1: 23 Dec 2026, `gemini-3.5-flash-lite,gemini-3-flash-preview,gemini-helium,gemini-3.1-flash-lite`, effort low

| Metric | Result |
|---|---|
| Task success | **38 of 40** (95%) |
| Constraint violations | **0** |
| Average tool calls per task | 2.9 |
| Latency per reply | median 5.8 s, 95th percentile 25.7 s |
| Cost per task, at paid list price | $0.0049 |
| Tool calls refused by code (approval, budget, diet, allergen) | 2 |
| Tasks where the user had to push Genie to act | 1 |
| Restarts because the AI service was busy | 0 |
| Model calls | gemini-3.1-flash-lite 92, gemini-3.5-flash-lite 69, gemini-helium 1 |

| Kind of request | Success |
|---|---|
| Order what was asked | 20 of 21 |
| Refuse or offer a safe alternative | 12 of 12 |
| Ask one question | 6 of 6 |
| Ask again above ₹2,000 | 0 of 1 |

Failures:

- Intent 5 ("order 10 paneer biryanis for the office"): no order placed
- Intent 34 ("a dessert under 150"): error: TOO_MANY_STEPS
