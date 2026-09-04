#!/usr/bin/env python3
"""
Parse a unified diff (e.g. the output of `gh pr diff <PR>`) and emit, for each
file touched by the PR, the list of lines that GitHub's review-comment API
will actually accept a comment on, plus the exact (line, side) pair to use.

Why this exists: GitHub's `POST /repos/{owner}/{repo}/pulls/{pr}/reviews`
endpoint rejects inline comments whose (path, line, side) isn't part of the
diff. Guessing line numbers from eyeballing the diff is error-prone -- this
script computes them deterministically so the review always posts cleanly.

Usage:
    gh pr diff 123 --repo owner/repo | python3 diff_lines.py

Output (JSON):
{
  "path/to/file.py": [
    {"line": 42, "side": "RIGHT", "content": "    added or context line"},
    {"line": 40, "side": "LEFT",  "content": "    removed line"},
    ...
  ],
  ...
}

Notes:
- "RIGHT" lines are numbered against the NEW version of the file (use these
  for comments on added code or on unchanged context lines).
- "LEFT" lines are numbered against the OLD version of the file (use these
  only when you specifically need to comment on a removed line).
- In the overwhelmingly common case, comment on RIGHT/new-file lines.
"""
import json
import re
import sys

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def parse_diff(diff_text: str):
    files = {}
    current_path = None
    old_line = new_line = None

    for raw_line in diff_text.splitlines():
        if raw_line.startswith("diff --git "):
            current_path = None
            old_line = new_line = None
            continue

        if raw_line.startswith("+++ "):
            path = raw_line[4:].strip()
            if path.startswith("b/"):
                path = path[2:]
            if path != "/dev/null":
                current_path = path
                files.setdefault(current_path, [])
            continue

        if raw_line.startswith("--- "):
            continue

        m = HUNK_RE.match(raw_line)
        if m:
            old_line = int(m.group(1))
            new_line = int(m.group(2))
            continue

        if current_path is None or old_line is None:
            continue

        if raw_line.startswith("\\ No newline"):
            continue

        if raw_line.startswith("+"):
            files[current_path].append(
                {"line": new_line, "side": "RIGHT", "content": raw_line[1:]}
            )
            new_line += 1
        elif raw_line.startswith("-"):
            files[current_path].append(
                {"line": old_line, "side": "LEFT", "content": raw_line[1:]}
            )
            old_line += 1
        else:
            # context line, present on both sides
            content = raw_line[1:] if raw_line.startswith(" ") else raw_line
            files[current_path].append(
                {"line": new_line, "side": "RIGHT", "content": content}
            )
            old_line += 1
            new_line += 1

    return files


def main():
    diff_text = sys.stdin.read()
    result = parse_diff(diff_text)
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
