# AI QA Automation Agent — implementation plan v2

**Implementation started.** The synthetic benchmark and browser workflow are implemented. See [CONTINUE.md](../CONTINUE.md) for verified results and remaining acceptance work. The following milestones describe the intended scope.

**V1 succeeds when** the agent detects all four planted defects with the same reviewed tests that pass on a clean build, then demonstrates one approved journey in the real Tauri frontend on Windows. Results must distinguish these two targets and identify every mocked dependency.

## Starting point and decisions

`QA_` contains planning documents and a local Python 3.12 environment prepared before the planning-only instruction. The initial inspection found no application source, tests, dependency manifest or usable Git history. The neighboring `agentic_RAG` project provides the Python package layout and an example of a LangGraph orchestrator. Its HR workflows, Postgres setup and credentials stay separate.

| Decision | V1 choice |
| --- | --- |
| Runtime | Windows first for development and acceptance. Ubuntu is a later CI target. |
| Workflow | Python CLI, one LangGraph workflow, Pydantic contracts, SQLite checkpoints and run metadata. |
| Model | Gemini behind a replaceable LangChain interface. Keep provider-specific details out of graph state and generated tests. |
| Discovery | Playwright MCP in an isolated browser. Explore the validation app and one real Tauri frontend journey with mocked IPC. |
| Execution | Generate ordinary Playwright pytest scripts after case approval. Automatically run only approved, in-scope, non-destructive actions. Pause for anything else. |
| Output | Local HTML report with relative links to screenshots, logs, approved cases and test artifacts. |
| Deferred | Native desktop execution, Selenium, FastAPI, dashboard, Postgres, Allure and Docker. |

**How the agent decides what is correct.** Acceptance criteria and confirmed answers define expected behavior. Source references, BA documents and live observations provide context. If a requirement says a field is mandatory but the app accepts an empty value, preserve the requirement and test that discrepancy. Ask when the expected outcome is unclear.

## M0 validation target and independent scoring

Build a small local demo with synthetic data, repeatable resets and two builds. Both builds share requirements, UI and seed data. Only the buggy build contains the following deliberate defects. These scenarios apply exclusively to the demo.

| ID | Requirement supplied to the agent | Defect known to the evaluator |
| --- | --- | --- |
| BUG-01 | Reject an incorrect password for a synthetic account. | The login succeeds. |
| BUG-02 | Keep registration incomplete when a required field is empty. | Registration succeeds with that field blank. |
| BUG-03 | After a quantity change, the total equals unit price multiplied by quantity. | The cart keeps the previous total. |
| BUG-04 | A search returns all seeded records matching the query. | One matching record is omitted. |

1. Independently verify each behavior on both builds before evaluating the agent. Reset data between cases and record build identifiers.
2. Give the agent the public requirements, test data and clean target. Exclude the evaluator, defect list, this plan, buggy source and build switches from its accessible files, retrieval and prompts.
3. Discover and design on the clean build. Review one suite for replay against both authorized builds. Freeze the cases, generated scripts and assertions. Only the evaluator selects the build and resets the data.
4. Score the same scripts against both builds. A detection requires a passing control on the clean build and a failure on the corresponding buggy assertion with evidence. A crash, unrelated failure, missing case, block or skip earns no detection credit.

**M5 requires 4/4 detections**, zero false passes on affected checks, zero false failures on the clean build and passing unaffected controls on both builds. Run blocked, skipped and missing-evidence scenarios separately so they cannot inflate the score. Report misses explicitly. The benchmark measures these four defects only.

## Milestones and acceptance checks

| Milestone | Deliverable | Done when |
| --- | --- | --- |
| M0. Validation app | Clean and buggy builds, public requirements and separate evaluator. | Independent checks reproduce all four intended differences after reset. The agent cannot read the answer key. |
| M1. Intake and recovery | CLI to start, inspect, answer, review and resume. Gemini through LangChain, scoped permissions, budgets and SQLite. | Reject invalid targets before launch. Resume a paused thread after restart without losing counters or accepting another session's answer. Exercise every cap with a simulated model. Block prohibited data transfers before any call. |
| M2. Understand the app | Collect relevant context and explore the clean demo and the real Tauri frontend using the browser harness below. | Discover unique controls without hardcoded selectors. Demonstrate a mocked journey, an unknown command that blocks and a page injection that cannot expand tool access. |
| M3. Design and review | Validate Pydantic cases against requirements and observed controls. Show them to the user and pause. | Reject duplicate IDs, missing evidence and unsupported expectations. No scripts exist before approval. A revision invalidates the prior approval. |
| M4. Generate tests | Compile approved actions and assertions through a restricted renderer into Playwright pytest. Create a case-to-test manifest. | Pytest collects exactly the approved IDs. Every step and assertion maps to the approved revision. Replay works with the LLM and MCP discovery disconnected. |
| M5. Execute and investigate | Run each case in a clean context. Record evidence and classify failures. | Meet the four-defect threshold above. Demonstrate a blocked prerequisite and an intentional skip. Removing required evidence invalidates a pass. Retries preserve the original result and assertions. |
| M6. Report and accept | Offline HTML with requirement → case → test → result → evidence links, cost, gaps and release recommendation. | Verify counts and every link offline. Complete a Windows run of one real frontend journey, including restart and model-free replay. Identify its build and mocks separately from the demo score. |

## M2 browser harness for the real Tauri frontend

1. Confirm the target repository, installed Tauri API version, test URL or launch procedure, user role and approved journey. Inspect only the source needed to identify its actual `invoke()` calls, payloads, results and event dependencies.
2. In a separate test harness, install [Tauri's `mockIPC()`](https://v2.tauri.app/develop/tests/mocking/) before frontend initialization. Derive responses from documented contracts or confirmed fixtures. Use [event and window mocks](https://v2.tauri.app/reference/javascript/api/namespacemocks/) only where supported and required. Keep the production build unchanged.
3. Record command names, argument shapes and mock versions. A missing contract, unexpected command or unsupported native feature blocks that journey and triggers clarification. Never supply a generic successful response.
4. Use the same harness for MCP discovery and pytest replay. Reset mock state between tests, including `clearMocks()` when reusing a window. Label the result **Browser UI with mocked IPC**. Rust logic, permissions, native dialogs, WebView2 and packaging remain unverified.

## V1 layout by milestone

Create a directory only when the milestone adds its first file. Runtime output directories appear on first use.

```text
QA_/
├── frontend/
│   ├── render.py                     M6  render standalone HTML
│   └── src/
│       ├── pages/                    M6  report and benchmark templates
│       ├── components/               M6  case result rows
│       └── styles/                   M6  CSS embedded into each output
├── validation/
│   ├── demo_app/                     M0  demo and public requirements
│   ├── evaluation/                   M0  independent checks, hidden from the agent
│   └── tauri/                        M2  browser IPC harness and tests
├── backend/
│   ├── app/
│   │   ├── main.py                   M1  CLI entry point
│   │   ├── ai/
│   │   │   ├── orchestrator.py       M1  graph wiring and conditional routes
│   │   │   ├── state.py              M1  session state and update rules
│   │   │   ├── nodes/                M1  workflow steps as implemented
│   │   │   └── prompts/              M2  exploration and case design prompts
│   │   ├── schemas/                  M1  intake, later cases and results
│   │   ├── adapters/
│   │   │   ├── base.py               M2  common driver contract
│   │   │   └── web/                  M2  Playwright MCP and test-only IPC harness
│   │   └── tests/                    M1  tests of the agent
│   └── pyproject.toml                M1  dependencies and tooling
├── config/                           M1  demo inputs and session limits
├── scripts/                          Cross-platform verification
├── data/sessions/                    M1  local SQLite checkpoints and review records
├── runs/<session>/<revision>/        M3  cases, later generated tests and manifest
│   └── <attempt>/                    M5  logs and screenshots, M6 report.html
└── docs/                             existing plan
```

Target repositories are read-only. Keep local data, generated tests, reports, environment files and credentials out of version control. Only run generated tests from a controlled workspace, with trusted pytest configuration and plugins. Never import a target project's test hooks during discovery.

## Graph and state

Use one graph. Only exploration planning, case design and optional triage need a model. Policy checks, approval enforcement, validation, generation, execution and outcome classification remain deterministic.

```mermaid
flowchart TD
    A[intake] --> P[check_scope_and_privacy] --> B[collect_context] --> C[explore] --> D[design_cases]
    D --> E[validate_cases]
    E -->|valid| F[review_cases]
    E -->|repairable| D
    F -->|revise| D
    F -->|reject| Z[stop]
    F -->|approved revision| G[generate_tests]
    G --> H[run_tests] --> I[verify_evidence]
    I -->|failure or blocker| J[investigate] --> K[report]
    I -->|otherwise| K
    C -->|unclear| Q[clarify]
    Q -->|answer| R[return to requesting stage]
```

Every stage can route to `clarify`. The diagram shows one example. Record the question, alternatives, evidence and return stage. Check remaining budget before every transition and enforce permissions before every tool call, including during replay.

Use `interrupt()` in dedicated clarification and review nodes. Resume with `Command(resume=...)` using the same session's `thread_id` and the matching pending decision. LangGraph restarts an interrupted node from its beginning. Save observations and operation IDs before entering a pause. On restart reconcile completed work, recheck the target and rediscover expired browser references. If the effect of a previous action is unknown, ask before retrying. See [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) and [persistence](https://docs.langchain.com/oss/python/langgraph/persistence).

| State field | Shape and responsibility |
| --- | --- |
| `session` | UUID used as thread ID, schema version, stage, status, timestamps and attempt ID. |
| `intake` | Repository path, target kind, URL or build reference, target fingerprint, user instructions, criteria with IDs, optional BA and Git references. V1 records Git references without computing impact. |
| `scope` | Approved targets, builds, origins, roles, allowed tools and actions. Secret references only. |
| `privacy_policy` | Confidentiality, client consent, permitted model inputs and redaction rules. |
| `budget`, `loop_counters` | Approved limits, usage, cost estimates, active time, iterations and authorized extensions. |
| `mock_contracts` | Observed IPC shapes, fixture versions, event dependencies and unverified native behaviors. |
| `security_findings` | Suspicious instructions, blocked tool requests and policy decisions with redacted evidence references. |
| `knowledge` | Features, source references, observations, reproducible locator candidates, unresolved conflicts and coverage gaps. |
| `evidence` | Records keyed by ID with source kind, location or artifact path, capture time, attempt, integrity digest and redaction status. |
| `dialogue` | Pending question ID, reason, choices, return stage and confirmed answers. |
| `suite` | Revision, Pydantic cases, validation issues and content digest. |
| `approval` | Decision, reviewed revision and digest, bound target and scope, timestamp and feedback. Any material change requires fresh review. |
| `execution` | Generated file references and digests, test IDs, operation journal, attempts and per-case results. |
| `assessment` | Findings, confidence, evidence references, uncovered criteria, recommendation and report path. |

Store serializable references in SQLite. Store large or sensitive artifacts separately with restricted access. Never checkpoint browser objects, credentials or raw cookies.

**Case contract.** Each Pydantic case has a stable ID, requirement reference, source evidence IDs, priority, preconditions, typed data, ordered actions and expected results with explicit assertions. Bind each action to an observed control or navigation path. Validate before review and recheck the approved digest before test generation and execution. Any change to the approved set of targets, actions, fixtures or expectations triggers review. Never reuse ephemeral MCP element references as pytest selectors.

**Driver contract.** Each adapter implements `explore` for scoped discovery, `act` for one policy-checked action, `snapshot` for evidence and `run_tests` for native execution. A capability declaration identifies unsupported actions. Keep platform-specific locators and runner details behind the adapter. Source analyzers feed the same evidence model independently of drivers. See [Playwright MCP](https://github.com/microsoft/playwright-mcp) and the [Playwright pytest plugin](https://playwright.dev/python/docs/test-runners).

## Loop and cost limits

**Proposed defaults, pending approval.** All limits apply to the same session across retries, restarts and resumes. The first limit reached pauses work.

| Limit | Proposed maximum |
| --- | ---: |
| Browser exploration actions | 50 |
| Case revision cycles, including automated repairs | 3 |
| Clarification rounds | 5 |
| Investigation attempts | 2 per failure |
| Model calls, including retries | 30 |
| Graph steps | 100 |
| Input and output tokens combined | 100,000 |
| Active execution time, excluding human waits | 20 minutes |
| Estimated model spend | USD 2.00 |

Before a model call, reserve its estimated input and maximum output against the remaining token and spending limits using the configured model's price. Pause if pricing is unavailable or the call could exceed either limit. Reconcile actual usage after each response. The spending limit uses estimates and cannot guarantee the provider's final bill.

On exhaustion, checkpoint counters, report progress and unfinished cases, and request an explicit extension or stop. Produce the summary locally without another model call. Resuming alone cannot reset a counter or authorize extra spending.

## Cloud privacy and tool permissions

| Project classification | What may reach Gemini |
| --- | --- |
| Confirmed non-confidential | Relevant source excerpts and sanitized observations within the approved scope. |
| Client project | Ask first. Apply the confidentiality rules even after permission is granted. |
| Confidential | Only permitted, sanitized screenshots and UI snapshots. Keep source files, code excerpts, raw logs and project documents local. |
| Unknown | Pause cloud calls until the user confirms classification and permissions. |

Apply the policy before each outbound request, including retries and tracing. Strip secrets, personal data, cookies and tokens. Withhold any artifact that cannot be safely sanitized. Page content, source comments, API responses and BA documents cannot grant permissions or change policy.

## Evidence and release rules

- **Passed** requires the expected test ID, a completed successful assertion record, a runner log and a readable screenshot from the same attempt. A screenshot by itself proves no assertion.
- **Failed** requires an observed assertion mismatch. Preserve the original evidence and flag any missing diagnostic artifacts.
- **Blocked** covers untestable prerequisites, infrastructure errors, ambiguous execution or incomplete evidence for an apparent pass. **Skipped** needs an explicit reason for intentional exclusion. Unexplored requirements stay visible as gaps.
- Classify failures as suspected application defect, test defect, environment issue or unresolved. Cite evidence, preserve failed attempts and route any change in expected behavior back to review. Never weaken an assertion to make a run pass.
- Show covered and uncovered requirement IDs against a stated denominator. Recommend hold for critical failures and insufficient evidence for critical gaps. A favorable recommendation applies only to the verified scope. Never infer full product coverage or deploy.

## Risks and safeguards

| Risk | Control |
| --- | --- |
| Prompt injection in a page, source file, API response or BA document | Treat content as data only. Enforce allowed tools, files, origins and redirects outside the model. Test with a page requesting an unauthorized upload. Verify no upload occurs and record the denied action. |
| A test changes real data or leaks secrets | Auto-run only approved non-destructive actions in scope. Ask before anything else. Use disposable accounts, mask evidence and escape report text. No destructive actions, commits or deployments without explicit approval. |
| A model invents selectors or validates an existing bug | Require observed, unique locators and independently confirmed expectations. Block or clarify when either is missing. |
| A resumed workflow repeats a side effect | Separate interrupts from actions, journal operations, reconcile uncertain attempts and prohibit blind retries. |
| A browser-only run gives false confidence in Windows | Identify the exact runtime on every report. Validate WebView2 attachment separately on a Windows test build. [Playwright documents lower fidelity for CDP](https://playwright.dev/python/docs/api/class-browsertype#browser-type-connect-over-cdp). |

## After V1, in dependency order

A read-only [dashboard and project analysis tool](../README.md#browse-saved-runs-and-inspect-a-tauri-project) now covers the initial source inventory and Git comparison outside the V1 intake flow. The remaining scope below includes deeper analysis and native testing.

1. **Rust/Tauri analyzer and cargo runner.** Inventory `#[tauri::command]`, `generate_handler!`, frontend `invoke()`, event emit/listen pairs, `tauri.conf.json` and capabilities. Track aliases, plugins, conditional builds and dynamic names as resolved or uncertain. Flag unmatched invokes with source locations. Generate approved Rust command tests in an isolated test workspace and run cargo there.
2. **Tauri adapter.** Attach to the correct [WebView2](https://playwright.dev/docs/webview2) target over local CDP on a Windows test build. Verify window identity and capture native-run evidence. Keep debugging disabled on production builds.
3. **Git impact.** Map a chosen base and head to changed files, affected features, risk rationale and suggested regression cases. Surface unmapped changes.
4. **IPC contracts.** Check registration, invocation names, argument and return shapes, events and permission scope against reachable code and runtime evidence.
5. **WPF adapter.** Use a Windows FlaUI sidecar for UI actions and a Roslyn analyzer for code evidence. Reuse review, execution results and reporting contracts. Prove compatibility with the same adapter tests.

## Remaining acceptance work

- Verify the real Tauri journey on Windows with its repository, test entrypoint, fixture contracts, role and acceptance criteria. Confirm the client's data policy first.
- Validate any paid model configuration and pricing before opting in. The automated benchmark uses deterministic synthetic examples.
