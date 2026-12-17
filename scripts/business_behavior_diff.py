"""Render safe, fixed-schema comparisons for the POMICH PR pilot."""

import argparse
import json
import re
from pathlib import Path

RULES = {
    "duplicate_reuses_order": ("Repeated active submission returns the same order", True),
    "duplicate_keeps_one_order": ("Repeated active submission stores only one order", True),
    "cancelled_replay_stays_cancelled": ("Retry of a cancelled request does not reopen it", True),
    "new_intent_creates_order": ("New request after cancellation creates a new order", True),
    "completion_keeps_assignment": ("Repeat completion preserves the partner's new assignment", True),
    "completion_keeps_counter": ("Repeat completion does not increase the completed-order counter", True),
}


def load(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def short_sha(value):
    return value[:12] if re.fullmatch(r"[a-f0-9]{40}", value) else "unavailable"


def render(base, head, base_sha, head_sha):
    lines = [
        "## Business Behavior Diff",
        "",
        f"Base `{short_sha(base_sha)}` → PR `{short_sha(head_sha)}` · synthetic SQLite fixtures",
        "",
        "| Business rule | Base | PR | Result |",
        "| --- | --- | --- | --- |",
    ]
    counts = dict.fromkeys(("regressed", "fixed", "existing", "unchanged", "unavailable"), 0)
    for key, (label, expected) in RULES.items():
        a, b = base.get(key), head.get(key)
        def display(value):
            return ("Pass" if value is expected else "Fail") if type(value) is bool else "Unavailable"
        if type(a) is not bool or type(b) is not bool:
            status, kind = "Unavailable", "unavailable"
        elif a is expected and b is not expected:
            status, kind = "**Regressed**", "regressed"
        elif a is not expected and b is expected:
            status, kind = "**Fixed**", "fixed"
        elif b is not expected:
            status, kind = "Already failing", "existing"
        else:
            status, kind = "Unchanged", "unchanged"
        counts[kind] += 1
        lines.append(f"| {label} | {display(a)} | {display(b)} | {status} |")
    lines += ["", ", ".join(f"{n} {kind}" for kind, n in counts.items()) + ".",
              "", "Informational pilot. Existing test and deployment gates are unchanged.", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("head", type=Path)
    parser.add_argument("--base-sha", default="")
    parser.add_argument("--head-sha", default="")
    args = parser.parse_args()
    print(render(load(args.base), load(args.head), args.base_sha, args.head_sha))


if __name__ == "__main__":
    main()
