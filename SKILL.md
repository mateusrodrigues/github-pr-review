---
name: github-pr-review
description: Review a GitHub pull request using the `gh` CLI and post the result directly on GitHub as a real review (inline comments on specific lines, plus an Approve or Request Changes decision). Use whenever the user asks to review a PR, gives a github.com/.../pull/NNN URL, says "review this PR", "review PR #123 in owner/repo", or asks for a code review of a pull request that already exists on GitHub. Not for reviewing a local diff/branch that has no PR, and not for reviewing a patch pasted directly into chat (just review that inline as text).
---

# GitHub PR Review

Review a real GitHub pull request and post the review back to GitHub the way a
careful, terse human reviewer would: specific inline comments anchored to
exact lines, and a single clear decision (approve or request changes). The
reviewer reading it afterward — human or agent — should be able to skim it in
seconds, not parse a wall of text.

## Prerequisites

Requires the `gh` CLI, authenticated with permission to review PRs on the
target repo. Verify before starting:

```bash
gh auth status
```

If this fails, tell the user and stop — don't try to work around missing auth.

## Workflow

### 1. Resolve the PR

Accept either a full URL (`https://github.com/owner/repo/pull/123`) or a
repo + number (`owner/repo #123`, or just `#123` if the repo is obvious from
context/cwd). Parse `owner`, `repo`, and `pr_number` from whichever form you
get.

### 2. Gather context

```bash
gh pr view <pr_number> --repo <owner>/<repo> --json title,body,author,baseRefName,headRefName,additions,deletions,changedFiles,files,commits
gh pr diff <pr_number> --repo <owner>/<repo> > /tmp/pr.diff
```

Read the title, description, and diff. If the PR touches a file whose
surrounding logic you need to understand beyond the diff context lines (e.g.
to tell whether a change breaks a caller elsewhere), it's fine to pull more
context:

```bash
gh api repos/<owner>/<repo>/contents/<path>?ref=<headRefName> --jq '.content' | base64 -d
```

but don't go spelunking through the whole repo by default — the diff plus a
little targeted context is usually enough for a review of this kind.

#### Linked issue tickets

If an issue ticket is listed in the PR (Linear, Jira, etc.), read that
ticket's content (through the service's MCP, if available) to gather more
context. Look for ticket references in the PR title, body, and branch name —
e.g. a Linear ID like `ENG-123`, a Jira key like `PROJ-456`, or a link to the
ticket. For GitHub issues (`Fixes #123`), use
`gh issue view <number> --repo <owner>/<repo>`.

Use the ticket to check whether the PR actually does what was asked: missing
acceptance criteria, scope creep, or a fix for a different problem than the
one reported are all worth a comment. If no MCP for that service is
available, or the ticket can't be fetched, skip it and review from the PR
alone — don't block the review on it.

### 3. Compute addressable lines

GitHub's review API only accepts inline comments on lines that are actually
part of the diff. Don't guess line numbers by eye. Run:

```bash
python3 scripts/diff_lines.py < /tmp/pr.diff
```

This gives you, per file, every line you're allowed to comment on and the
exact `(line, side)` pair the API expects. `side: "RIGHT"` = new-file line
number (use this for almost everything — added code and context). `side:
"LEFT"` = old-file line number (only for commenting specifically on a removed
line). Only use `(path, line, side)` triples that appear in this output.

### 4. Decide: blocking or not

Read the diff and classify what you find. Use judgment, not a rigid checklist,
but as a strong default:

**Blocking:**
- Bugs: logic errors, off-by-one, unhandled null/undefined, race conditions
- Security issues: injection, secrets committed, missing auth checks, unsafe deserialization
- Breaking changes: altered public API/contract without a clear migration path, or without being flagged as intentional
- Missing tests for new non-trivial logic, or a change that clearly breaks an existing test
- Correctness issues that will cause the PR to misbehave in production

**Non-blocking:**
- Naming, formatting, style preferences
- Minor readability suggestions
- Optional refactors, "consider doing X instead"
- Small performance notes that aren't correctness issues
- Anything you'd mention but wouldn't hold up a merge for

If you're genuinely unsure whether something is blocking, mark it
non-blocking and say so plainly rather than escalating — false alarms erode
trust in the review faster than a missed nit does.

The review's overall decision (step 6) is `REQUEST_CHANGES` if *any* comment
is blocking, otherwise `APPROVE` — but each individual comment still carries
its own label and decoration regardless of the overall decision, per
Conventional Comments below.

### 5. Write the comments — Conventional Comments format

Every inline comment and the top-level summary follow the
[Conventional Comments](https://conventionalcomments.org/) format:

```
**<label>**[decorations]: <subject>

[discussion]
```

- **label** — one word naming the kind of comment. Use:
  | label | when |
  |---|---|
  | `issue` | something is actually wrong (bug, security, breaking change). Pair with a `suggestion` when the fix isn't obvious. |
  | `suggestion` | propose a concrete improvement — be explicit about *what* to change and *why* it's better. |
  | `nitpick` | trivial, preference-based. Always non-blocking. |
  | `question` | you suspect a problem but aren't sure — ask rather than assert. |
  | `todo` | small, necessary, uncontroversial change (e.g. "add this to the changelog"). |
  | `chore` | a process step that must happen before merge (e.g. "run the migration script") — link the process if one exists. |
  | `thought` / `note` | an idea or observation worth recording; always non-blocking. |

  Do **not** use the `praise` label, and don't write praise comments under any
  other label. No "nice use of X", no "clean implementation", no compliment
  tacked onto the front of a real comment. A review carries only comments that
  ask for or propose a change, or record a genuine observation or question. If
  a file is fine, say nothing about it.
- **decorations** — parenthesized, comma-separated, only when they add clarity. No space between the label and the opening parenthesis (e.g. `issue(blocking)`, `suggestion(non-blocking, security)`):
  - `(blocking)` / `(non-blocking)` — whether this specific comment must be resolved before merge. Add this explicitly on `issue` and `suggestion` comments since those are the ones whose blocking status is ambiguous by default; skip it on labels that are non-blocking by definition (`nitpick`, `thought`, `note`) unless you're overriding the default.
  - `(if-minor)` — resolve only if the fix is trivial; otherwise fine as-is.
  - Domain tags like `(security)`, `(test)`, `(perf)` are fine when they help the author triage, but don't stack more than one or two — a wall of decorations defeats the purpose.
- **subject** — the whole point, in one line. State the problem or the
  proposal directly. No preamble ("I noticed that...", "It looks like...").
- **discussion** (optional) — at most 1-2 short sentences of supporting
  context or reasoning. Omit entirely when the subject line already says
  everything that needs saying; don't manufacture discussion to fill space.

**Good:**
- `**nitpick**: rename to isValid — reads clearer at the call site.`
- `**issue**(blocking): user can be undefined here if fetch() 404s.` + discussion: `This throws before the check below runs — move the null check up.`
- `**question**(non-blocking): This removes the auth check that was here before — intentional, or leftover from a rebase?`

**Bad (avoid this style):**
- `I think this might potentially be an issue because if the user object happens to be undefined for some reason, which could occur if the fetch request fails to find a matching user, then this line would throw an error, so it might be worth considering adding a null check here just to be safe.`
- `Great work overall! Just a small nitpick here 😊 — maybe consider possibly renaming this variable if you think it makes sense?` (no label, no decoration, padded with hedging and praise it doesn't need)
- `**praise**: Clean use of the existing retry helper instead of hand-rolling backoff here.` (praise comments don't belong in a review at all)

Encode each comment's `body` as `"**<label>**[decorations]: <subject>\n\n<discussion>"` (omit the blank line and discussion when there is none).

### 6. Build and submit the review

Assemble one review with all comments, submitted in a single API call so it
posts as one atomic review (not a scattering of separate comments).

Write a JSON payload:

```json
{
  "body": "<short top-level summary, see below>",
  "event": "REQUEST_CHANGES",
  "comments": [
    {"path": "src/foo.py", "line": 14, "side": "RIGHT", "body": "**issue**(blocking): user can be undefined here if fetch() 404s.\n\nThis throws before the check below runs — move the null check up."},
    {"path": "src/foo.py", "line": 40, "side": "RIGHT", "body": "**nitpick**: rename to isValid — reads clearer at the call site."}
  ]
}
```

- `event` is `"REQUEST_CHANGES"` if any comment is labeled `issue`,
  `suggestion`, `todo`, or `chore` with a `(blocking)` decoration (or a label
  that defaults to blocking, per the table in step 5); otherwise `"APPROVE"`.
  Only use `"COMMENT"` if the user explicitly asked for comments-only with no
  decision.
- `body` (the top-level summary) also follows Conventional Comments where it
  naturally fits, but stays short — one line, sometimes two. It is not a
  restatement of every comment. Examples:
  - Requesting changes: `**issue**(blocking): Two issues inline (null check, removed auth check) — rest looks solid.`
  - Approving clean: `**note**: LGTM.`
  - Approving with nits: `**nitpick**: LGTM, a couple of small nits inline, nothing blocking.`

  The summary is not a place to route praise around the rule above — "LGTM" is
  the whole approval, with no appended compliments.
- General observations that aren't tied to a specific line (e.g. "consider
  splitting this PR" or a question about overall approach) go in `body` too,
  briefly, in the same `**label**[decorations]: subject` form — don't force them into a line
  comment that isn't a natural fit.

Save the payload to a file and submit:

```bash
gh api --method POST repos/<owner>/<repo>/pulls/<pr_number>/reviews --input /tmp/review.json
```

### 7. Report back

Tell the user, briefly, what you posted: the decision (approved / changes
requested), how many blocking comments vs nits, how many prior threads you
resolved (if any), and link to the PR. Don't repeat the full text of every
comment back in chat — they can read it on GitHub; a one-line summary is
enough unless they ask to see the detail.

## Edge cases

- **Draft PRs**: still reviewable; note in your chat reply that it's a draft
  if the decision was Request Changes (approving a draft is unusual — flag it
  and ask if that's really what they want before submitting an APPROVE on a
  draft).
- **PR already has reviews**: check `gh pr view --json reviews` and read
  existing review comments before adding your own, so you're not repeating
  something already flagged or reviewing a state that's since been fixed.

  If any existing review threads were opened by the account `gh` is
  authenticated as (`gh api user --jq .login`), check whether the PR author
  has since addressed each one — a follow-up commit that fixes it, or a
  reply claiming it's done — and independently verify the fix actually holds
  before trusting it; don't resolve on the author's say-so alone. Fetch the
  threads via GraphQL (the REST API can't resolve threads):

  ```bash
  gh api graphql -f query='
    query($owner:String!, $repo:String!, $pr:Int!) {
      repository(owner:$owner, name:$repo) {
        pullRequest(number:$pr) {
          reviewThreads(first: 100) {
            nodes {
              id
              isResolved
              comments(first: 1) { nodes { author { login } body } }
            }
          }
        }
      }
    }' -f owner=<owner> -f repo=<repo> -F pr=<pr_number>
  ```

  For each unresolved thread whose first comment's author matches your
  login and whose issue is genuinely fixed, resolve it:

  ```bash
  gh api graphql -f query='
    mutation($id:ID!) { resolveReviewThread(input: {threadId: $id}) { thread { isResolved } } }' -f id=<thread_id>
  ```

  Do this quietly — no separate chat callout is needed for threads you
  resolve. If you leave one unresolved because you're not convinced the fix
  is right, say so explicitly, by name, in your reply.
- **Huge PRs**: if the diff is enormous (hundreds of changed lines across many
  files), still review it, but keep the same comment density — don't
  manufacture extra nitpicks just because there's more surface area. Silence
  on a file you found no issues with is fine and expected.
- **No issues at all, nothing to say**: approve with a bare `**note**: LGTM.`
  and no inline comments. That's a complete, correct review — don't pad it
  with praise for the parts that were fine.
