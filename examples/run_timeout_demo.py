#!/usr/bin/env python3
"""Host demo for Soul v0.6 wall-clock timeouts.

The demo search tool sleeps far past its schema timeout. Soul
stops waiting after one second, the step fallback runs, and the
program finishes instead of hanging. The sleeping thread is a
daemon; Soul is honest that it may still finish in the background.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from soul import run_source


def slow_search(query, limit=3, cancel=None):
    # A cooperative tool: it watches the cancel event Soul sets
    # on timeout and stops itself.
    for _ in range(100):
        if cancel is not None and cancel.is_set():
            return ["cancelled"]
        time.sleep(0.1)
    return [f"late result for {query}"]


def main():
    source = (Path(__file__).parent
              / "timeouts.soul").read_text(encoding="utf-8")
    started = time.monotonic()
    runtime = run_source(source, tools={"web.search": slow_search})
    print(f"Finished in {time.monotonic() - started:.1f} seconds.")
    for event in runtime.trace:
        if event["event"] in ("tool_timeout", "step_fallback",
                              "step_recovered", "time_budget"):
            print(" ", event)


if __name__ == "__main__":
    main()
