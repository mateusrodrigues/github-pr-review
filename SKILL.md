---
name: github-pr-review
description: >-
  Perform a structured, Copilot-style code review on a GitHub pull request or
  local git branch diff, and post GitHub PR reviews directly via `gh` with
  severity badges (High, Medium, Low), linked inline findings, and
  first-review vs. follow-up summaries. Use whenever the user asks to review a
  PR, gives a github.com/.../pull/NNN URL, says "review this PR", "review PR
  #123 in owner/repo", or asks to review a local branch diff or changeset
  before merging.
---

# GitHub PR Review (Copilot-Style)

Conduct a high-signal, context-aware pull request review modeled after GitHub
Copilot Code Review: inspect surrounding code to avoid false positives, anchor
concise inline findings to exact diff lines (with `suggestion` blocks where
localized), and post an atomic review with a scannable overview (verdict header,
summary, severity-badged links to every inline finding, and either "What
changed in this PR" on the first review or "N resolved since last review" on
follow-ups).

## Prerequisites

- **GitHub PR review**: requires `gh` CLI authenticated with permission to
  review PRs on the target repo. Verify before starting:
  ```bash
  gh auth status
  ```
  If this fails, tell the user and stop — don't try to work around missing auth.
- **Local branch / working tree review**: requires `git` in the local repo.

## Workflow

### 1. Resolve Target & Gather Context

Determine whether the target is a **GitHub PR** (full URL
`https://github.com/owner/repo/pull/123`, `owner/repo #123`, `#123` in the
current repo, or the current branch's PR) or a **local branch / working tree
diff** (no PR):

#### GitHub PR

```bash
gh pr view <pr_number> --repo <owner>/<repo> --json title,body,author,isDraft,baseRefName,headRefName,additions,deletions,changedFiles,files,commits,reviews
gh pr diff <pr_number> --repo <owner>/<repo> > /tmp/pr.diff
```

Read the title, description, and diff. Do **not** review diff hunks in
isolation — when a change interacts with callers, types, error paths, or state
lifecycles outside the hunk, pull the surrounding file context:

```bash
gh api repos/<owner>/<repo>/contents/<path>?ref=<headRefName> --jq '.content' | base64 -d
```

Don't go spelunking through the whole repo by default — the diff plus targeted
context is usually enough.

#### Local Branch / Working Tree (No PR)

Identify the base branch (e.g. `main` or `master`) and inspect commits and
diff:

```bash
git log --oneline <base>..HEAD
git diff <base>...HEAD
```

If reviewing uncommitted work, include `git diff` and `git diff --staged`.

#### Repository Guidelines & Linked Tickets

- **Repo guidelines**: check for `GEMINI.md`, `CLAUDE.md`, `AGENTS.md`,
  `.github/copilot-instructions.md`, and linter/formatter configs; treat them
  as authoritative.
- **Skip noise**: skip generated and lock files (`package-lock.json`,
  `yarn.lock`, `Cargo.lock`, minified bundles) unless specifically relevant.
- **Linked issue tickets**: look for ticket references in the PR title, body,
  and branch name (Linear ID like `ENG-123`, Jira key like `PROJ-456`, GitHub
  `Fixes #123`). Read the ticket via the service's MCP (if available) or
  `gh issue view <number> --repo <owner>/<repo>` to verify acceptance criteria
  and catch scope creep or mismatched fixes. If no MCP is available or the
  ticket can't be fetched, skip it — don't block the review on it.

### 2. Check Prior Reviews & Resolve Addressed Threads (GitHub PRs)

Determine your authenticated GitHub login and check whether you have already
reviewed this PR:

```bash
gh api user --jq .login
```

- **First review by you on this PR**: you will include the collapsed
  **What changed in this PR** section and omit **resolved since last review**.
- **Subsequent review by you on this PR**: you will omit **What changed in this
  PR**, carry forward any still-open findings (without `· New`), and resolve +
  list any findings fixed since your last review.

Fetch existing review threads via GraphQL (REST cannot resolve threads):

```bash
gh api graphql -f query='
  query($owner:String!, $repo:String!, $pr:Int!) {
    repository(owner:$owner, name:$repo) {
      pullRequest(number:$pr) {
        reviewThreads(first: 100) {
          nodes {
            id
            isResolved
            comments(first: 10) {
              nodes {
                author { login }
                url
                body
              }
            }
          }
        }
      }
    }
  }' -f owner=<owner> -f repo=<repo> -F pr=<pr_number>
```

Also inspect your previous review body (look for `<!-- pr-review-overview-v2 -->`
in `reviews`) to recover each prior finding's exact `severity`, `title`, and
`#discussion_r<id>` `url`.

For every unresolved thread whose first comment's author matches your login:
1. Check whether the latest code actually fixes the issue — **independently
   verify** the fix in the current diff/files; never resolve on the author's
   say-so alone.
2. **Genuinely fixed**: resolve the thread quietly and add it to
   `resolved_since_last_review`:
   ```bash
   gh api graphql -f query='
     mutation($id:ID!) { resolveReviewThread(input: {threadId: $id}) { thread { isResolved } } }' -f id=<thread_id>
   ```
3. **Author replied (question, incomplete fix, or pushback)**: read all
   replies in the thread and evaluate them against the code, specs, and linked
   tickets:
   - **Reasoned pushback / "won't fix" that holds** (e.g., an intentional
     trade-off, an invariant enforced elsewhere that you missed, or a low/medium
     item explicitly deferred to a concrete follow-up issue): accept it, post a
     brief acknowledgment reply in the thread if helpful, resolve the thread,
     and include it in `resolved_since_last_review`.
   - **Question, incomplete fix, or pushback that doesn't hold** (e.g., the
     bug or security risk still reproduces): keep the thread unresolved, reply
     directly inside the GitHub thread explaining concisely what's still missing
     or answering the question (no filler, no praise), and carry it forward in
     `existing_open_findings` (without `· New`):
     ```bash
     gh api graphql -f query='
       mutation($id:ID!, $body:String!) {
         addPullRequestReviewThreadReply(input: {pullRequestReviewThreadId: $id, body: $body}) {
           comment { url }
         }
       }' -f id=<thread_id> -f body="<concise reply>"
     ```
4. **Unchanged / no new activity**: leave it unresolved, carry it forward in
   `existing_open_findings` (without `· New`), and don't post a duplicate
   comment or redundant bump reply.

Also read other reviewers' existing comments so you don't duplicate
already-flagged issues.

### 3. Compute Addressable Diff Lines (GitHub PRs)

GitHub's review API only accepts inline comments on lines that appear in the
diff. Never guess line numbers by eye. Run:

```bash
python3 scripts/diff_lines.py < /tmp/pr.diff
```

This emits, per file, every valid `(line, side)` pair:
- `side: "RIGHT"` = new-file line number (use for added code and context lines).
- `side: "LEFT"` = old-file line number (only when commenting specifically on a
  removed line).

Only use `(path, line, side)` triples present in this output. For multi-line
comments or `suggestion` blocks spanning multiple lines, also set `start_line`
and `start_side` within the same hunk.

### 4. Analyze Changes & Classify Findings

Follow the priority-ordered rubric and severity guide in
[references/review-checklist.md](./references/review-checklist.md):

- **High**: blocking bugs, security vulnerabilities, data loss, race
  conditions, broken public contracts.
- **Medium**: important correctness, reliability, flaky/missing tests, or
  resource-handling issues that should be fixed before merge.
- **Low**: minor edge cases, doc inaccuracies, or small non-blocking
  improvements.

When unsure between two severities, pick the lower one. Suppress stylistic
nitpicks unless they violate explicit repo rules or hurt correctness.

#### Inline Comment Style

Keep every inline comment direct, neutral, and actionable (2–4 sentences):
- State **what** is wrong and **why** it matters (concrete failure scenario).
- State the concrete fix. Include a GitHub ` ```suggestion ` block whenever the
  fix is a localized replacement:
  ````markdown
  ```suggestion
  // corrected code
  ```
  ````
- **No praise comments** — no "nice use of X", no "clean implementation", no
  compliments tacked onto a finding. Silence on clean files is expected.
- **No preamble or hedging** — skip "I noticed that..." or "Maybe consider...".

#### Verdict & GitHub Event

| Verdict (`verdict`) | Header | When | Default `event` |
| --- | --- | --- | --- |
| `approval_recommended` | `### 🟢 Approval recommended` | No open issues remain and the changes are sound. | `APPROVE` |
| `changes_recommended` | `### 🟡 Changes recommended` | One or more open issues (new or carried over). | `REQUEST_CHANGES` if any High or Medium open issue; `COMMENT` if only Low open issues. |
| `needs_closer_look` | `### 🔵 Needs a closer look` | No open inline issues, but human judgment is needed (e.g. missing external spec/design doc, unrun platform CI, or architectural trade-off). | `COMMENT` |

Only override `event` to `"COMMENT"` when the user explicitly asks for a
comment-only review with no decision (or when approving a draft PR — see Edge
Cases).

### 5. Copilot-Style Overview Format

The review body mirrors GitHub Copilot Code Review's overview layout:

1. **Verdict header**: `### 🟢 Approval recommended`,
   `### 🟡 Changes recommended`, or `### 🔵 Needs a closer look`.
2. **Summary paragraph**: 1–3 concise sentences summarizing the core findings,
   why a closer look is needed, or confirming no active issues remain.
3. **Open issues** (or `**No open issues** 🎉`):
   - Expanded collapsible `<details open>` with
     `<summary><strong>N open issue(s)</strong></summary>`.
   - Ordered by severity (`High` → `Medium` → `Low`), each item displaying
     Copilot's theme-aware `<picture>` severity badge, the finding title linked
     to its inline comment (`#discussion_r<id>`), and ` · New` for findings
     introduced in this review (omitted for carried-over open issues).
4. **Resolved since last review** (subsequent reviews only, when ≥ 1 issue was
   resolved):
   - Collapsed `<details>` with
     `<summary><strong>N resolved since last review</strong></summary>`,
     listing each resolved issue with its badge and link.
5. **What changed in this PR** (first review only):
   - Collapsed `<details>` with
     `<summary><strong>What changed in this PR</strong></summary>`, containing
     a one-sentence overview, a `**Changes:**` bullet list, and a
     `| File | Description |` markdown table.

`scripts/submit_review.py` automatically renders this exact format, including
Copilot's dark/light `<picture>` badges from `github.githubassets.com`.

### 6. Submit or Present the Review

#### GitHub PR — Atomic Submission via `scripts/submit_review.py`

Write the structured review spec to `/tmp/review.json`:

```json
{
  "verdict": "changes_recommended",
  "event": "REQUEST_CHANGES",
  "summary": "Cached client sessions bypass server-pin revocation during resumption, and early-stream assertions are scheduling-dependent.",
  "new_findings": [
    {
      "severity": "high",
      "title": "Revoked server pins do not invalidate cached client sessions",
      "path": "src/tls.rs",
      "line": 508,
      "side": "RIGHT",
      "body": "Reusing the client config allows resumption after a server pin is removed because rustls skips `verify_server_cert` on resumption. Invalidate cached sessions or rebuild the client config whenever pins change, and add a revoked-server resumption test."
    }
  ],
  "existing_open_findings": [],
  "resolved_since_last_review": [],
  "what_changed": {
    "summary": "Adds pinned raw-public-key authentication over QUIC and WebSocket.",
    "changes": [
      "Implements shared TLS configurations and pinning verifiers.",
      "Adds handshake, rejection, and resumption tests."
    ],
    "files": [
      {"path": "src/tls.rs", "description": "Implements keys, pinning, and TLS configs."}
    ]
  }
}
```

- On **subsequent reviews**, omit `what_changed` and populate
  `existing_open_findings` and `resolved_since_last_review` with `{severity,
  title, url}` objects from your prior review.
- Submit atomically:
  ```bash
  python3 scripts/submit_review.py --repo <owner>/<repo> --pr <pr_number> --input /tmp/review.json
  ```
  Under the hood, when `new_findings` is non-empty, the script creates a
  pending review with the inline comments, fetches their assigned
  `#discussion_r<id>` URLs, renders the final overview body with live links,
  and submits the pending review in one atomic event (cleaning up the pending
  review if anything fails). When `new_findings` is empty, it submits in a
  single `POST` call.

#### Local Branch / Working Tree (No PR)

Present the review directly in chat using the same Copilot-style format (you
can run `python3 scripts/submit_review.py --render-only --input /tmp/review.json`
to render the overview), followed by each finding grouped by file with line
ranges and `suggestion` blocks. Then offer next actions:
- **Apply fixes locally**: apply accepted suggestions to the working tree and
  re-run relevant tests.
- **Post to GitHub**: if a PR exists for the branch, ask for confirmation
  before posting.

### 7. Report Back

For GitHub PR reviews, reply briefly with:
- The verdict and event posted (e.g. `🟡 Changes recommended` / `REQUEST_CHANGES`)
- Counts of new open findings (by severity), carried-over open findings, and
  resolved prior threads (if any)
- A clickable link to the PR (or submitted review URL)

Don't repeat the full text of every inline comment in chat — the user can read
them on GitHub. If you left any prior thread unresolved because you weren't
convinced the fix holds, mention it explicitly by title in your reply.

## Edge Cases

- **Draft PRs**: still reviewable. Note in your chat reply that it's a draft.
  Before submitting `APPROVE` on a draft PR, ask the user if they really want
  to approve a draft (or use `COMMENT` instead).
- **Existing pending review**: GitHub allows only one pending review per user
  per PR. If `submit_review.py` reports a pending-review conflict, inform the
  user rather than silently deleting their in-progress draft review.
- **Huge PRs**: keep the same high-signal comment density — don't manufacture
  extra findings just because the diff is large. Group generated or repetitive
  files concisely in the `What changed in this PR` table.
- **Clean PR (no issues at all)**: post `### 🟢 Approval recommended` with a
  1-sentence summary, `**No open issues** 🎉`, and (on first review)
  `What changed in this PR`, with `event: "APPROVE"`. Don't pad it with praise.
