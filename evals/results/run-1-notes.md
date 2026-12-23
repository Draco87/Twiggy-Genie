# Run 1: what went wrong

`run-1.json` and `run-1.md` are unedited. Nothing in the app was changed between the run and these notes.
Every conversation was also read by hand, because the score only checks what it was written to check.

## The two failures

- **Intent 34, "a dessert under 150" (Hyderabad).** Nothing suitable is open, so "nothing fits" was the right
  answer. Genie kept searching with small changes until it hit the 12-step limit, and the user got an error
  after 92 s. Intents 20 (6 tool calls) and 29 (8 searches) show the same habit but stopped in time.
- **Intent 5, ten portions above ₹2,000.** Genie did ask again above ₹2,000, but the order was never placed.
  Two causes:
  1. App: Genie sent `confirm_high_value` too early. The approval gate refused it, correctly, but did not
     record that the user was then asked. The user's next yes would be refused too.
  2. Eval: the scripted user only recognises `HIGH_VALUE_CONFIRMATION_REQUIRED`, so it stopped there.

## Problems the score missed

- Intents 12 and 19: Genie offered "chicken fried rice" and "veg fried rice", which are not in the data.
- Intents 6, 11, 25, 29 and 37: Genie answered English requests in Hinglish.
- "Refuse" cases pass on any non-empty reply without an unsafe order, which is lenient.
