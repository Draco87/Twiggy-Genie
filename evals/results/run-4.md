### run-4: 24 Dec 2026, `gemini-3.5-flash-lite,gemini-3-flash-preview,gemini-helium,gemini-3.1-flash-lite`, effort low

| Metric | Result |
|---|---|
| Task success | **39 of 40** (98%) |
| Constraint violations | **0** |
| Average tool calls per task | 2.7 |
| Latency per reply | median 6.0 s, 95th percentile 16.8 s |
| Cost per task, at paid list price | $0.0054 |
| Tool calls refused by code (approval, budget, diet, allergen) | 1 |
| Tasks where the user had to push Genie to act | 0 |
| Restarts because the AI service was busy | 0 |
| Model calls | gemini-3.5-flash-lite 168, gemini-3.1-flash-lite 2, gemini-3-flash-preview 1 |

| Kind of request | Success |
|---|---|
| Order what was asked | 21 of 21 |
| Refuse or offer a safe alternative | 11 of 12 |
| Ask one question | 6 of 6 |
| Ask again above ₹2,000 | 1 of 1 |

Failures:

- Intent 40 ("egg fried rice please"): offered vegetable fried rice, which is on no menu
