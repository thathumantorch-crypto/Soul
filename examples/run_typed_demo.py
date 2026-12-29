#!/usr/bin/env python3
"""Host demo for Soul v0.3 typed tool schemas.

The demo search tool is a stand-in and says so. What runs for real:
input validation before the call, output validation after it, and
the checker catching a bad literal argument without running
anything. The second half shows a tool breaking its output
contract and Soul refusing the result.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from soul import SoulError, check_source, run_source


def demo_search(query, limit=3):
    return [f"demo result {i + 1} for {query}"
            for i in range(limit)]


def broken_search(query, limit=3):
    return 42


def main():
    source = (Path(__file__).parent
              / "typed_tools.soul").read_text(encoding="utf-8")

    print("Good tool, honoring its contract:")
    run_source(source, tools={"web.search": demo_search})

    print()
    print("Broken tool, returning a number instead of list<text>:")
    run_source(source, tools={"web.search": broken_search})

    print()
    print("Checker catching a bad literal argument, nothing runs:")
    problems = check_source(
        'can use web.search\n'
        'tool web.search { input query: text output list<text> }\n'
        'say tool web.search(42)\n')
    for problem in problems:
        print(" ", SoulError(problem["error"], problem["message"],
                             problem["line"], problem["hint"]))


if __name__ == "__main__":
    main()
