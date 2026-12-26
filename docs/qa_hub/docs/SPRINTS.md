# Sprint plan (2 days)
Finish each "Done when" before starting the next sprint.

## Day 1
**Sprint 1: screen check on the real ERP**
- Install: `pip install playwright pywinauto pillow`. Use a test database.
- Add `AutomationProperties.AutomationId` to one create screen.
- Done when: Check screen lists every field and button on it.

**Sprint 2: one create test**
- Upload the story, fill in steps and checks, Approve and run.
- Add a check that the record is still there after reopening.
- Done when: PASS on a good build, FAIL on a build with a planted bug.

## Day 2
**Sprint 3: smart drafts and safety**
- Run a local Ollama model. Block running until the user confirms the test database.
- Done when: drafted cases use only real control names.

**Sprint 4: report and logs**
- HTML report; attach lines from the ERP or server log file.
- Done when: each failure shows expected, observed, screenshot and log in simple English.

**Sprint 5: chat, then Tauri** (only if 1 to 4 work)
- Done when: "check screen" in chat works, and one chatbot test runs.

**If time is short:** cut Sprint 5 first, then the HTML report. Keep approval and the saved-record check.
