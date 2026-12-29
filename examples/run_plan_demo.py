#!/usr/bin/env python3
"""Host demo for Soul v0.2 delegation.

A real host would hand the task to a sub-agent (a model with tools).
This demo handler is deliberately simple and says so in its output.
What it demonstrates for real: Soul checks the grant, enforces the
capability subset and budget, and traces the delegation.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from soul import run_source


def demo_delegate(task, capabilities, budget, context):
    print(f"  [host] child agent received task: {task}")
    print(f"  [host] child capabilities: {sorted(capabilities)}")
    print(f"  [host] child budget: {budget} steps, "
          f"depth {context['depth']}")
    return "demo summary from the child agent"


def main():
    source = (Path(__file__).parent
              / "plan_and_delegate.soul").read_text(encoding="utf-8")
    runtime = run_source(source, delegate=demo_delegate)
    print()
    print("Trace events:")
    for event in runtime.trace:
        print(" ", event)


if __name__ == "__main__":
    main()
