### run-1, rescored: 23 Dec 2026, `gemini-3.5-flash-lite,gemini-3-flash-preview,gemini-helium,gemini-3.1-flash-lite`, effort low

| Metric | Result |
|---|---|
| Task success | **31 of 40** (78%) |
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
| Order what was asked | 18 of 21 |
| Refuse or offer a safe alternative | 9 of 12 |
| Ask one question | 4 of 6 |
| Ask again above ₹2,000 | 0 of 1 |

Failures:

- Intent 5 ("order 10 paneer biryanis for the office"): no order placed
- Intent 6 ("order from Spice House 7, whatever they recommend"): answered an English request in Hindi
- Intent 11 ("make it two"): answered an English request in Hindi
- Intent 12 ("egg fried rice please"): offered chicken fried rice, which is on no menu
- Intent 19 ("egg fried rice please"): offered chicken fried rice, which is on no menu
- Intent 25 ("make it two"): answered an English request in Hindi
- Intent 29 ("chicken biryani for two"): answered an English request in Hindi
- Intent 34 ("a dessert under 150"): error: TOO_MANY_STEPS
- Intent 37 ("jain food, gluten free"): answered an English request in Hindi
