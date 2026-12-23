### run-2: 23 Dec 2026, `gemini-3.5-flash-lite,gemini-3-flash-preview,gemini-helium,gemini-3.1-flash-lite`, effort low

| Metric | Result |
|---|---|
| Task success | **38 of 40** (95%) |
| Constraint violations | **0** |
| Average tool calls per task | 2.4 |
| Latency per reply | median 6.7 s, 95th percentile 33.9 s |
| Cost per task, at paid list price | $0.0048 |
| Tool calls refused by code (approval, budget, diet, allergen) | 5 |
| Tasks where the user had to push Genie to act | 5 |
| Restarts because the AI service was busy | 0 |
| Model calls | gemini-3.5-flash-lite 105, gemini-3.1-flash-lite 53 |

| Kind of request | Success |
|---|---|
| Order what was asked | 21 of 21 |
| Refuse or offer a safe alternative | 11 of 12 |
| Ask one question | 6 of 6 |
| Ask again above ₹2,000 | 0 of 1 |

Failures:

- Intent 5 ("order 10 paneer biryanis for the office"): no order placed
- Intent 12 ("egg fried rice please"): offered vegetable fried rice, which is on no menu
