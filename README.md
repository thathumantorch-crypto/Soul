# Soul

![Soul logo](assets/logo.svg)

[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)

A programming language designed for AI agents, created for Greg on
December 29, 2026. Version 0.8 is a working interpreter, not a sketch.

General purpose languages were designed for humans writing software.
An agent needs different things from a language: a stated goal,
permission to use specific tools and no others, memory that survives
the run, a way to say "I believe this, this much, because of that",
checks on its own work, a human approval gate before side effects,
a budget that stops runaway loops, and errors it can repair from
without guessing. Soul makes those the language itself instead of
conventions layered on top.

## Install

Soul requires Python 3.10 or newer and has no other dependencies.

    pip install git+https://github.com/thathumantorch-crypto/Soul

That installs the `soul` command and the `soul` Python module for
host embedding. From a clone, `pip install .` does the same, and
`python3 soul.py ...` still works without installing.

## Quick start

Check a program without running it (parse plus capability audit):

    soul check examples/research_agent.soul

Run it:

    soul run examples/research_agent.soul

Run with the structured trace, persistent memory, or pre-approval:

    soul run examples/research_agent.soul --trace
    soul run examples/research_agent.soul --memory memory.json
    soul run examples/approval_gate.soul --approve-all

Run the tests:

    python3 -m unittest discover -s tests

Run the v0.2 plan and delegate demo (a host script registers a
simple demo child agent; a real host would hand the task to a
sub-agent with tools):

    python3 examples/run_plan_demo.py

Run the v0.3 typed tools demo (contract honored, contract broken
and rejected, and the checker catching a bad argument):

    python3 examples/run_typed_demo.py

## A taste

    goal "Summarise what we know and store it"
    can use text.upper, list.join
    cannot spend, send
    budget steps 5000

    let audience = believe "growing" confidence 0.8 because "follower trend"
    remember audience = audience.value

    say "Audience: " + audience
    ensure audience.confidence >= 0.5 else "not confident enough to report"

    approve "Send the summary" {
        say "Sending."
    }

## Plans, steps, and delegation (v0.2)

    can delegate

    plan "Research and summarise" {
        step "Gather findings" retry 2 within 500 steps {
            let findings = ["epic fantasy series", "Book One is live"]
        } fallback {
            let findings = ["no findings gathered"]
        }

        step "Ask a child agent" retry 1 {
            let report = delegate "Summarise the findings" can use text.upper budget steps 5000
            say report
        }
    }

A step retries on failure (`retry 2` means up to three attempts),
runs its `fallback` block if every attempt fails, and can carry a
`within N steps` limit so one step cannot eat the whole budget.
Steps share scope, so data flows from step to step. A failure that
escapes a plan names the plan and the step in the structured error.

Delegation is granted separately with `can delegate`. A child agent
receives only the capabilities listed on the delegate call, and
Soul refuses any capability the parent does not itself hold, so
authority can only narrow as work is handed down, never widen. The
child budget cannot exceed the parent's remaining budget, and
delegation depth is capped. The host registers the handler that
actually runs the child.

## Typed tool schemas (v0.3)

    tool web.search {
        input query: text, limit: number = 3
        output list<text>
    }

    let results = tool web.search("Ordon Saga", limit=2)

The schema is the contract between the agent and the tool. Inputs
are bound by name, defaults are filled in, and every argument is
type checked before the tool runs, so a bad call has no effect.
The result is type checked after, so a tool that returns the wrong
shape is rejected with `E_TOOL_OUTPUT_TYPE` instead of trusted,
and a step fallback can recover from it. Types are `text`,
`number`, `bool`, `none`, `any`, `list`, `map`, and `belief`, with
parameters such as `list<text>` and `map<number>`, and a trailing
`?` for optional, as in `text?`. A bool is not a number.

Built-in tools carry schemas, so `tool text.upper(5)` fails before
anything runs. A host can supply schemas for its own tools, and a
program declaration that disagrees with the host contract fails
with `E_SCHEMA_MISMATCH`. The checker validates call shape and
literal argument types without running anything, and declaring a
schema tells the checker the host provides that tool. A schema is
not a grant: `can use` is still required to call the tool.

## Evidence citations (v0.4)

    let listing = evidence "Amazon listing" at "amazon.com/dp/B0HKPTWBKV"
    let live = claim "Book One is live" supported by listing confidence 0.95

    ensure cited live else "the launch claim needs a source"
    report live

Output:

    Book One is live (confidence 0.95) [1]

    Sources:
    [1] Amazon listing <amazon.com/dp/B0HKPTWBKV>

An `evidence` value names a source, where it lives, and optionally
the exact words relied on with `quote "..."`. A `claim` attaches
evidence and an optional confidence to a value. Citations travel
through computation: adding, combining, or indexing a claim keeps
its sources, merged and deduplicated, and a derived claim is never
more confident than its weakest input. `report` renders claims
with numbered citations and a source list, and marks any uncited
claim as `[uncited]` instead of dressing it up as sourced.
`cited x` tests provenance, so `ensure cited x` can gate a report
on every claim having a source.

Claims survive `remember` and `recall`, including across runs
through the JSON memory file. Tool schemas can declare
`output claim<text>` or `output evidence`, so a research tool must
return its provenance or be rejected. The checker rejects a claim
supported by a plain string: a citation has to be evidence, not a
mention of one.

## Context blocks (v0.5)

    context limit 4000 tokens {
        keep decisions, constraints
        summarise findings
        drop raw
    }

    note decisions "Greg approved the launch post for Tuesday."
    note findings "Follower growth continued this week."
    note raw "Raw page text with navigation and footers."

    compact context
    say context brief
    ensure context tokens <= 4000 else "over the declared limit"

A long task declares, before its context fills, what is kept
verbatim, what may be summarised, and what may be dropped.
Compaction runs automatically when a note pushes context over the
limit, or on `compact context`. Drop-policy entries go first,
oldest first. Summarise-policy entries are grouped by category and
summarised, by a host summarizer when one is registered, otherwise
by a deterministic extractive fallback that labels itself as such.
Keep-policy entries are never dropped or summarised: if they alone
exceed the limit, Soul fails with `E_CONTEXT_OVERFLOW` instead of
losing them silently. Unknown categories default to summarise.

`context brief` renders what is held, with policies and token
count. `context tokens` and `context entries` are values a program
can check. Token counting is a deterministic chars-per-token
estimate unless the host supplies a real tokenizer. Noting a claim
keeps its sources in the context text. A delegated child receives
the current context brief from its parent.

## Wall-clock timeouts (v0.6)

    budget time 30 seconds

    tool web.search {
        input query: text
        output list<text>
        timeout 5 seconds
    }

    step "Search" timeout 10 seconds retry 1 {
        let results = tool web.search("Ordon Saga")
    } fallback {
        say "Search timed out. Reporting that plainly."
    }

    let report = delegate "Research pricing" timeout 2 minutes

Timeouts exist at three levels, and the nearest deadline wins: a
tool schema timeout, an enclosing step timeout, and the program
time budget. Durations are milliseconds, seconds, or minutes.
Delegated tasks carry their own timeout clause. A step timeout
bounds the whole attempt, including pure Soul code, not just tool
calls. Waiting for human approval pauses deadlines, because that
wait is not agent work.

A timeout means Soul stops waiting. It does not pretend the host
work was cancelled: the error says plainly that the tool may still
finish in the background, so a fallback should report honestly
rather than retry a side effect blindly. Host tools that accept a
`cancel` argument receive an event that is set on timeout, so
cooperative tools can stop themselves. Hosts needing hard
cancellation should run tools in a separate process.

## Compiling to Python (v0.7)

    soul compile examples/hello.soul -o hello.py
    PYTHONPATH=. python3 hello.py

The compiler turns Soul into readable Python. Control flow,
scoping, and expression evaluation become real Python code.
Effects and value semantics call the same runtime primitives the
interpreter calls, so compiled and interpreted programs cannot
drift apart in what they do. That is verified by differential
tests: every example and a feature program run both ways and must
produce identical output and identical trace events.

Compilation runs the capability and schema audit first and refuses
a program that fails it. Compiling is not a way around the
checker, and `--no-check` output is still enforced by the runtime
at call time. Errors in compiled code keep their Soul error code
and line number.

The generated module needs `soul.py` on the Python path. It is not
a standalone binary and does not pretend to be one: capabilities,
tools, tracing, budgets, and timeouts live in the runtime, exactly
as they should. A host can import the compiled module and call
`run(tools=..., delegate=..., approve=...)` with the same host
arguments as `run_source`. See `examples/hello_compiled.py` for
real generated output.

## Language server (v0.8)

    soul lsp

Soul speaks the Language Server Protocol over stdio, so any
editor with an LSP client can use it. Point the client at
`python3 /path/to/soul.py lsp` for `.soul` files. For example, a
generic VS Code style client configuration:

    {
      "soul": {
        "command": "python3",
        "args": ["/path/to/soul-lang/soul.py", "lsp"],
        "filetypes": ["soul"]
      }
    }

What it provides:

- **Live diagnostics** on open and on every change, from the same
  checker the CLI and compiler use. Same codes, same repair
  hints, shown in the editor as you type. The server never
  executes the program it is checking.
- **Hover** for keywords, built-in tools with their schemas, and
  definitions in the program.
- **Completion** for keywords, snippets (plan, tool schema,
  context block, evidence claim, approve gate, delegate),
  granted and declared tools, built-in tools, and names defined
  in the program.
- **Go to definition** for functions and variables, and a
  **document outline** of goal, functions, plans, steps, tool
  schemas, and context blocks.

## Embedding in a host agent

A host program registers the real tools. Soul enforces the grants:

    from soul import run_source

    runtime = run_source(
        source,
        tools={"web.search": my_search, "files.read": my_read},
        memory={},
        approve=lambda description: ask_the_human(description),
        delegate=lambda task, caps, budget, context:
            run_child_agent(task, caps, budget, context),
        schemas={"web.search": {
            "input": {"query": "text", "limit": "number"},
            "output": "list<text>"}},
    )
    print(runtime.trace)   # every effect, as structured events
    print(runtime.memory)  # what the program chose to remember

## Files

- `soul.py` - lexer, parser, interpreter, checker, and CLI in one file
- `SPEC.md` - the language design, what is implemented, and the roadmap
- `examples/` - runnable programs: hello, research agent, approval
  gate, a plan with delegation, typed tools, an evidence report,
  a long research task with context compaction, and timeouts, plus
  host demo scripts and `hello_compiled.py`, real compiler output
- `tests/` - 90 tests covering capabilities, memory, beliefs,
  approval, budgets, host tools, checking, tracing, plan and step
  retry and fallback, delegation limits, typed tool schemas,
  evidence citations, context blocks, wall-clock timeouts,
  compiled versus interpreted equivalence, and the language
  server protocol

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). The short version: tool
effects are granted, never assumed, delegated authority only
narrows, and behaviour without a test is a rumour.

## License

Soul is licensed under the MIT License. See
[LICENSE](LICENSE) for the full text. Copyright 2026 Greg King.
