# Decisions

## Architecture Overview

This project is a small Django REST Framework application for persisted
codebase research. A client starts work with `POST /api/research-sessions/`,
passing either a GitHub repository URL or a local path plus a question. The API
normalizes or reuses a `Repository`, creates a `ResearchSession`, then runs the
agent inline during the request. The agent talks to an LLM adapter, exposes
repository and database tools, logs each tool call, saves important findings,
and stores a final cited answer for later retrieval through the session detail
and repository history endpoints.

The largest deliberate shortcut is synchronous execution. Running the agent
inside the POST request keeps the take-home easy to review and avoids
Celery, Redis, queues, workers, and deployment-specific background
infrastructure inside the 20-hour constraint. For this demo, that trade-off is
acceptable because the workflow is simple to run locally and the persistence
model still shows the complete state transition.

## Database Schema Rationale

The schema is normalized around four core records. `Repository` stores the
source type, canonical URL or local path, normalized identity, display name,
and last analyzed timestamp. `ResearchSession` stores the question, status,
answer, error, timing, token usage, and metadata. `Finding` stores cited
evidence by session, file path, line range, note, confidence, and category.
`ToolCall` stores every tool invocation with ordered sequence numbers,
arguments, structured result, summary, status, duration, and timestamps.

Repository identity is unique by source type and normalized identifier so that
repeat runs for the same repo can reuse history. SQLite is the default because
it makes clean local review fast, while PostgreSQL is supported through
`DATABASE_URL` for a more production-like deployment.

## Agent And Tools

The LLM boundary is explicit. `LLM_PROVIDER=demo` uses a deterministic adapter
for no-secret demos and tests. `LLM_PROVIDER=openai` uses the OpenAI SDK behind
the same adapter interface, so the rest of the application does not depend on
provider-specific response shapes. `RepositoryTools(session)` owns repository
inspection for one session, which lets list, search, and read operations log
their `ToolCall` rows against the correct run.

The exposed tools are intentionally small: list files, search code, read a file
range, save a finding, list past sessions, and get previous findings. Public
GitHub repositories are shallow-cloned into `.repo_cache/`; local paths are
resolved directly. File listing, search results, read ranges, file sizes, and
tool result payloads are bounded to control context growth. Common noisy or
unsafe paths are excluded, and path traversal is rejected.

The agent stops when the model returns a final answer or when `AGENT_MAX_STEPS`
is reached. A final answer is guarded: it must follow at least one successful
repository evidence tool call and include a file/line citation. Prior sessions
and findings are available through database tools, but the prompt requires
final claims to be verified again with repository tools.

## Context, Cost, And Latency

The design favors predictable local behavior over broad automation. Bounded
tool outputs and max steps prevent runaway token usage. The deterministic demo
adapter makes the project reviewable without API keys or network calls beyond
optional GitHub cloning. The synchronous API path increases request latency,
but it makes the state machine visible and keeps operational cost low for the
take-home scope.

## AI Tool Usage

I used Codex/ChatGPT as an AI coding assistant throughout the task. I used it
to break the work into milestones, scaffold Django/DRF code, draft tests,
review implementation risks, and refine documentation. I made the architecture
decisions myself, reviewed generated code before accepting it, ran the test
suite and lint checks after each milestone, and adjusted the output when AI
suggestions were too broad or not aligned with the time constraint.

Specific AI-assisted areas included planning and milestone breakdown, Django
models and API scaffolding, repository tool edge cases and tests, agent loop
test coverage, and README/DECISIONS drafting. Manual ownership included the
final architecture choices, scope control, code review and auditing, running
verification, and deciding what to defer.

## Limitations And Future Work

The main next step is moving execution to a background worker: return
`202 Accepted`, poll session status, and add cancellation, timeouts, and
retries.
Other improvements would include authentication, streaming progress updates,
better GitHub cache management, richer language-aware search, cost accounting,
and broader provider support.
