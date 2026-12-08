#!/usr/bin/env python3
"""
Render and submit a Copilot-style GitHub pull request review with severity
badges and live links to every inline review comment.

Why this exists:
GitHub does not assign `#discussion_r<id>` URLs to inline comments until the
review is created. To produce an atomic review whose top-level summary links
directly to every newly posted inline comment (without editing after the fact
or sending a notification with broken links), this script:
  1. Creates a *pending* review (`POST /pulls/{pr}/reviews` without `event`)
     containing the new inline comments (when there are any).
  2. Fetches the created comment URLs (`GET /pulls/{pr}/reviews/{id}/comments`).
  3. Renders the Copilot-style overview markdown with exact High/Medium/Low
     badges and live `#discussion_r<id>` links.
  4. Submits the pending review (`POST /pulls/{pr}/reviews/{id}/events`) with
     the final `body` and `event` (`APPROVE`, `REQUEST_CHANGES`, or `COMMENT`).

When there are no new inline comments, it submits the review in a single
`POST /pulls/{pr}/reviews` call. Use `--render-only` to print the formatted
markdown without calling the GitHub API (useful for local branch reviews or
previewing before posting).

Input JSON schema (via stdin or `--input <path>`):
{
  "verdict": "changes_recommended" | "approval_recommended" | "needs_closer_look",
  "event": "REQUEST_CHANGES" | "APPROVE" | "COMMENT",
  "summary": "1-3 sentence summary of findings or readiness.",
  "new_findings": [
    {
      "severity": "high" | "medium" | "low",
      "title": "Concise finding title shown in the overview list",
      "path": "src/foo.py",
      "line": 42,
      "side": "RIGHT",
      "start_line": 40,        // optional, for multi-line comments
      "start_side": "RIGHT",   // optional, for multi-line comments
      "body": "Concise explanation of the issue and fix (may include ```suggestion)."
    }
  ],
  "existing_open_findings": [
    {
      "severity": "high" | "medium" | "low",
      "title": "Previously flagged issue still unresolved",
      "url": "https://github.com/owner/repo/pull/123#discussion_r4814654763"
    }
  ],
  "resolved_since_last_review": [
    {
      "severity": "high" | "medium" | "low",
      "title": "Previously flagged issue fixed in latest commits",
      "url": "https://github.com/owner/repo/pull/123#discussion_r4814654725"
    }
  ],
  "what_changed": {            // include on first review only; omit on subsequent reviews
    "summary": "One-sentence summary of what the PR does.",
    "changes": [
      "First high-level change.",
      "Second high-level change."
    ],
    "files": [
      {"path": "src/foo.py", "description": "Short description of file changes."}
    ]
  }
}

Usage:
  # Render markdown only (dry-run / local diff review)
  python3 scripts/submit_review.py --render-only --input /tmp/review.json

  # Submit to GitHub
  python3 scripts/submit_review.py --repo owner/repo --pr 123 --input /tmp/review.json
"""
import argparse
import json
import subprocess
import sys
from typing import Any

OVERVIEW_MARKER = "<!-- pr-review-overview-v2 -->"

VERDICT_HEADERS = {
    "approval_recommended": "### 🟢 Approval recommended",
    "changes_recommended": "### 🟡 Changes recommended",
    "needs_closer_look": "### 🔵 Needs a closer look",
}

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}

BADGES = {
    "high": (
        '<picture>'
        '<source media="(prefers-color-scheme: dark)" srcset="https://github.githubassets.com/static/images/icons/copilot-code-review/high-v2-dark.svg">'
        '<source media="(prefers-color-scheme: light)" srcset="https://github.githubassets.com/static/images/icons/copilot-code-review/high-v2-light.svg">'
        '<img src="https://github.githubassets.com/static/images/icons/copilot-code-review/high-v2-light.png" alt="High severity" width="62" height="18" align="texttop">'
        '</picture>'
    ),
    "medium": (
        '<picture>'
        '<source media="(prefers-color-scheme: dark)" srcset="https://github.githubassets.com/static/images/icons/copilot-code-review/medium-v2-dark.svg">'
        '<source media="(prefers-color-scheme: light)" srcset="https://github.githubassets.com/static/images/icons/copilot-code-review/medium-v2-light.svg">'
        '<img src="https://github.githubassets.com/static/images/icons/copilot-code-review/medium-v2-light.png" alt="Medium severity" width="62" height="18" align="texttop">'
        '</picture>'
    ),
    "low": (
        '<picture>'
        '<source media="(prefers-color-scheme: dark)" srcset="https://github.githubassets.com/static/images/icons/copilot-code-review/low-v2-dark.svg">'
        '<source media="(prefers-color-scheme: light)" srcset="https://github.githubassets.com/static/images/icons/copilot-code-review/low-v2-light.svg">'
        '<img src="https://github.githubassets.com/static/images/icons/copilot-code-review/low-v2-light.png" alt="Low severity" width="62" height="18" align="texttop">'
        '</picture>'
    ),
}

VALID_EVENTS = {"APPROVE", "REQUEST_CHANGES", "COMMENT"}


def _validate_severity(value: str) -> str:
    sev = str(value).strip().lower()
    if sev not in BADGES:
        raise ValueError(f"Invalid severity {value!r}; expected one of: high, medium, low")
    return sev


def _format_finding_item(severity: str, title: str, url: str | None, is_new: bool) -> str:
    badge = BADGES[_validate_severity(severity)]
    label = f"[{title}]({url})" if url else title
    suffix = " · New" if is_new else ""
    return f"- {badge} {label}{suffix}"


def render_overview(
    spec: dict[str, Any],
    new_finding_urls: list[str | None] | None = None,
) -> str:
    verdict = spec.get("verdict")
    if verdict not in VERDICT_HEADERS:
        raise ValueError(
            f"Invalid verdict {verdict!r}; expected one of: {', '.join(VERDICT_HEADERS)}"
        )

    summary = (spec.get("summary") or "").strip()
    if not summary:
        raise ValueError("'summary' must be a non-empty string")

    existing_open = spec.get("existing_open_findings") or []
    new_findings = spec.get("new_findings") or []
    resolved = spec.get("resolved_since_last_review") or []
    what_changed = spec.get("what_changed")

    if new_finding_urls is None:
        new_finding_urls = [f.get("url") for f in new_findings]
    elif len(new_finding_urls) != len(new_findings):
        raise ValueError("new_finding_urls length must match new_findings length")

    # Combine existing open + new findings, ordered by severity (high -> medium -> low),
    # preserving existing-before-new order within each severity tier.
    open_entries: list[tuple[int, int, str, str, str | None, bool]] = []
    for idx, item in enumerate(existing_open):
        sev = _validate_severity(item["severity"])
        open_entries.append(
            (SEVERITY_ORDER[sev], idx, sev, item["title"].strip(), item.get("url"), False)
        )
    offset = len(existing_open)
    for idx, (item, url) in enumerate(zip(new_findings, new_finding_urls)):
        sev = _validate_severity(item["severity"])
        open_entries.append(
            (SEVERITY_ORDER[sev], offset + idx, sev, item["title"].strip(), url, True)
        )
    open_entries.sort(key=lambda e: (e[0], e[1]))

    parts: list[str] = [
        OVERVIEW_MARKER,
        "",
        VERDICT_HEADERS[verdict],
        "",
        summary,
        "",
    ]

    if open_entries:
        count = len(open_entries)
        noun = "issue" if count == 1 else "issues"
        lines = [
            "<details open>",
            f"<summary><strong>{count} open {noun}</strong></summary>",
            "",
        ]
        for _, _, sev, title, url, is_new in open_entries:
            lines.append(_format_finding_item(sev, title, url, is_new))
        lines.append("</details>")
        parts.append("\n".join(lines))
    else:
        parts.append("**No open issues** 🎉")

    if resolved:
        resolved_entries: list[tuple[int, int, str, str, str | None]] = []
        for idx, item in enumerate(resolved):
            sev = _validate_severity(item["severity"])
            resolved_entries.append(
                (SEVERITY_ORDER[sev], idx, sev, item["title"].strip(), item.get("url"))
            )
        resolved_entries.sort(key=lambda e: (e[0], e[1]))

        lines = [
            "<details>",
            f"<summary><strong>{len(resolved_entries)} resolved since last review</strong></summary>",
            "",
        ]
        for _, _, sev, title, url in resolved_entries:
            lines.append(_format_finding_item(sev, title, url, is_new=False))
        lines.append("</details>")
        parts.append("")
        parts.append("\n".join(lines))

    if what_changed:
        wc_lines = [
            "<details>",
            "<summary><strong>What changed in this PR</strong></summary>",
            "",
        ]
        wc_summary = (what_changed.get("summary") or "").strip()
        if wc_summary:
            wc_lines.append(wc_summary)
            wc_lines.append("")

        changes = what_changed.get("changes") or []
        if changes:
            wc_lines.append("**Changes:**")
            for bullet in changes:
                wc_lines.append(f"- {bullet.strip()}")
            wc_lines.append("")

        files = what_changed.get("files") or []
        if files:
            wc_lines.append("| File | Description |")
            wc_lines.append("| ---- | ----------- |")
            for f in files:
                fpath = f["path"].strip()
                fdesc = f["description"].strip().replace("|", "\\|")
                wc_lines.append(f"| `{fpath}` | {fdesc} |")

        # Strip trailing blank line inside details if present
        while wc_lines and wc_lines[-1] == "":
            wc_lines.pop()
        wc_lines.append("</details>")
        parts.append("")
        parts.append("\n".join(wc_lines))

    return "\n".join(parts) + "\n"


def _gh_api(method: str, endpoint: str, payload: dict[str, Any] | None = None) -> Any:
    cmd = ["gh", "api", "--method", method, endpoint]
    input_bytes = None
    if payload is not None:
        cmd.extend(["--input", "-"])
        input_bytes = json.dumps(payload).encode("utf-8")

    proc = subprocess.run(cmd, input=input_bytes, capture_output=True)
    if proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        stdout = proc.stdout.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"gh api {method} {endpoint} failed ({proc.returncode}): {stderr or stdout}")

    raw = proc.stdout.decode("utf-8").strip()
    return json.loads(raw) if raw else None


def _build_api_comment(finding: dict[str, Any]) -> dict[str, Any]:
    comment: dict[str, Any] = {
        "path": finding["path"],
        "line": int(finding["line"]),
        "side": finding.get("side", "RIGHT"),
        "body": finding["body"],
    }
    if finding.get("start_line") is not None:
        comment["start_line"] = int(finding["start_line"])
        if finding.get("start_side"):
            comment["start_side"] = finding["start_side"]
    return comment


def _match_comment_urls(
    new_findings: list[dict[str, Any]],
    created_comments: list[dict[str, Any]],
) -> list[str | None]:
    """Match created GitHub review comments back to new_findings to extract html_url."""
    remaining = list(created_comments)
    urls: list[str | None] = []

    for finding in new_findings:
        target_path = finding["path"]
        target_line = int(finding["line"])
        target_body = finding["body"].strip()
        matched_idx = None

        # Prefer exact (path, line, body) match
        for idx, c in enumerate(remaining):
            c_line = c.get("line") if c.get("line") is not None else c.get("original_line")
            if (
                c.get("path") == target_path
                and c_line == target_line
                and (c.get("body") or "").strip() == target_body
            ):
                matched_idx = idx
                break

        # Fallback: exact (path, body)
        if matched_idx is None:
            for idx, c in enumerate(remaining):
                if c.get("path") == target_path and (c.get("body") or "").strip() == target_body:
                    matched_idx = idx
                    break

        # Final fallback: positional
        if matched_idx is None and remaining:
            matched_idx = 0

        if matched_idx is not None:
            matched = remaining.pop(matched_idx)
            urls.append(matched.get("html_url"))
        else:
            urls.append(None)

    return urls


def submit_review(repo: str, pr: int, spec: dict[str, Any]) -> dict[str, Any]:
    event = spec.get("event")
    if event not in VALID_EVENTS:
        raise ValueError(f"Invalid event {event!r}; expected one of: {', '.join(sorted(VALID_EVENTS))}")

    new_findings = spec.get("new_findings") or []

    # Validate before making any API calls
    render_overview(spec)

    if not new_findings:
        body = render_overview(spec, new_finding_urls=[])
        return _gh_api(
            "POST",
            f"repos/{repo}/pulls/{pr}/reviews",
            {"body": body, "event": event},
        )

    # Step 1: Create a pending review (omit `event`) with all new inline comments
    api_comments = [_build_api_comment(f) for f in new_findings]
    pending = _gh_api(
        "POST",
        f"repos/{repo}/pulls/{pr}/reviews",
        {"comments": api_comments},
    )
    review_id = pending["id"]

    try:
        # Step 2: Fetch created comments to obtain their exact html_url (#discussion_r<id>)
        created_comments = _gh_api(
            "GET",
            f"repos/{repo}/pulls/{pr}/reviews/{review_id}/comments?per_page=100",
        )
        urls = _match_comment_urls(new_findings, created_comments or [])

        # Step 3: Render final Copilot-style overview with live links and submit atomically
        body = render_overview(spec, new_finding_urls=urls)
        submitted = _gh_api(
            "POST",
            f"repos/{repo}/pulls/{pr}/reviews/{review_id}/events",
            {"body": body, "event": event},
        )
        return submitted
    except Exception:
        # Clean up the pending review so we don't leave a dangling draft review behind
        try:
            _gh_api("DELETE", f"repos/{repo}/pulls/{pr}/reviews/{review_id}")
        except Exception:
            pass
        raise


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Render and submit a Copilot-style GitHub PR review."
    )
    parser.add_argument("--input", help="Path to review JSON file (defaults to stdin)")
    parser.add_argument("--repo", help="Target repository in owner/repo format")
    parser.add_argument("--pr", type=int, help="Pull request number")
    parser.add_argument(
        "--render-only",
        action="store_true",
        help="Render the overview markdown to stdout without calling GitHub",
    )
    args = parser.parse_args()

    if args.input:
        with open(args.input, "r", encoding="utf-8") as fh:
            spec = json.load(fh)
    else:
        spec = json.load(sys.stdin)

    if args.render_only:
        sys.stdout.write(render_overview(spec))
        return

    if not args.repo or not args.pr:
        parser.error("--repo and --pr are required unless --render-only is set")

    result = submit_review(args.repo, args.pr, spec)
    json.dump(
        {
            "id": result.get("id"),
            "state": result.get("state"),
            "html_url": result.get("html_url"),
        },
        sys.stdout,
        indent=2,
    )
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
