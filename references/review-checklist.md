# PR Review Checklist & Severity Rubric

## Review Rubric (Priority Order)

Evaluate changes in context — inspect callers, types, error paths, and state lifecycles before flagging an issue.

1. **Correctness & Edge Cases**
   - Logic bugs, off-by-one errors, null/undefined/empty inputs, boundary conditions
   - Async/await mistakes, unhandled rejections/errors, missing returns
   - State mutations, stale closures, incorrect boolean logic
2. **Security & Privacy**
   - Unsanitized input reaching SQL, shell, HTML/DOM, deserialization, or path operations
   - Missing authentication/authorization checks on new endpoints or actions
   - Hardcoded secrets, tokens, or overly verbose error/PII logging
   - Revocation, session caching, or permission-tightening gaps
3. **Concurrency, Reliability & Performance**
   - Race conditions, deadlocks, scheduling-dependent assertions or behavior
   - Unclosed files, streams, DB connections, or event listeners
   - Swallowed errors, missing fsync/cleanup/rollback on partial failure
   - N+1 queries, unbounded loops/allocations, blocking I/O on hot paths
4. **Contracts & Compatibility**
   - Breaking changes to public APIs, CLI flags, DB schemas, or serialized formats without migration/flagging
   - Scope mismatch against linked issue tickets or repository guidelines (`GEMINI.md`, `CLAUDE.md`, `AGENTS.md`, `.github/copilot-instructions.md`)
5. **Tests**
   - Missing unit/integration tests for new non-trivial logic or bug fixes
   - Flaky, timing-dependent, or brittle tests that assert mocks instead of observable behavior

## Severity Classification

| Severity | Meaning | Examples |
| --- | --- | --- |
| **High** | Blocking bug, security vulnerability, data loss, race condition, or breaking contract that will cause real failures in production or violate core invariants. | Auth/pin bypass, silent data truncation, unhandled panic on valid input, race causing corruption, breaking public API change. |
| **Medium** | Important correctness, reliability, testability, or maintainability flaw that should be fixed before merge, though less catastrophic than High. | Scheduling-dependent flaky test, missing edge-case error handling, missing test coverage for non-trivial new logic, leaked resource on error path. |
| **Low** | Minor edge case, documentation inaccuracy, or small non-blocking improvement worth addressing. | Misleading doc claim, minor cleanup, small non-critical edge case, clear readability fix. |

- **When unsure between two severities**, choose the lower one — false alarms erode trust faster than a conservatively rated finding.
- **Suppress noise**: skip purely stylistic nitpicks unless they violate explicit repository rules or hurt correctness. Never write praise comments.

## Verdict Mapping

| Header | When to Use | Default GitHub `event` |
| --- | --- | --- |
| `### 🟢 Approval recommended` | No open issues remain and the changes are sound. | `APPROVE` |
| `### 🟡 Changes recommended` | One or more open issues (High, Medium, or Low) exist. | `REQUEST_CHANGES` if any High or Medium open issue; `COMMENT` if only Low open issues (or if user asked for comment-only). |
| `### 🔵 Needs a closer look` | No open inline issues, but human judgment is required (e.g., missing external design doc/spec context, unrun platform CI/hardware tests, or architectural trade-offs that cannot be verified from the diff alone). | `COMMENT` |
