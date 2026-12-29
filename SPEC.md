# Soul Language Specification, v0.2

Soul is a programming language whose primary author and reader is an
AI agent, with a human approving what matters. Every design choice
below answers a failure mode agents actually have in general purpose
languages.

## Design principles

1. **Intent first.** A program states its goal before it acts, so a
   reviewer, a trace, or a second agent can judge the work against
   the intent rather than reverse engineering it from side effects.
2. **Effects are granted, never assumed.** Tool access is denied by
   default. `can use` grants named tools. `cannot` overrides any
   grant, including wildcards. A program that tries to spend or send
   without a grant fails before the call, not after.
3. **Uncertainty is a value.** Agents constantly hold beliefs that
   are not facts. `believe` forces a confidence and a source, and
   printing a belief shows both, so uncertainty cannot silently
   harden into fact downstream.
4. **Memory is a primitive.** `remember` and `recall` are language
   constructs, persisted by the host between runs, not a database
   the agent has to remember to use correctly.
5. **Verification is built in.** `ensure` states a condition the
   program checks about its own work. Failure stops the program
   with a stated reason. The error hint tells the agent to fix the
   cause, not delete the check.
6. **Humans gate side effects.** `approve` blocks run only after a
   yes from the host's approval callback. Denial skips the block and
   is recorded in the trace. Nothing sends, spends, or deletes on
   an agent's say-so alone unless the host pre-approves.
7. **Budgets stop runaways.** `budget steps N` caps execution. An
   infinite loop is a structured error, not a hung process or a
   burned token budget.
8. **Everything is traced.** Goal, grants, tool calls and results,
   memory reads and writes, beliefs, checks, and approvals are
   recorded as structured events the host can audit or replay.
9. **Errors are repair instructions.** Every error carries a code, a
   line number, and a hint written as the fix ("add a line near the
   top: can use text.upper"). `--json-errors` emits them as JSON so
   an agent can self-repair in a loop: check, read error, edit,
   check again.
10. **One way to write things.** Small keyword set, no semicolons,
    braces for blocks, `#` comments. Token-light and hard to
    generate wrong, which matters when the author is a model.
11. **Recovery is declared, not improvised.** A `plan` is a sequence
    of named `step`s. Each step can declare `retry`, a `fallback`
    block, and a `within N steps` limit. When a failure escapes, the
    structured error names the plan and the step, so the agent (or
    the human) knows exactly where the work broke.
12. **Authority only narrows.** Delegation is its own grant
    (`can delegate`). A child agent receives only the capabilities
    listed on the `delegate` call, and Soul refuses any capability
    the parent does not hold. A child can never be more powerful
    than its parent, its budget cannot exceed the parent's
    remaining budget, and delegation depth is capped.
13. **Tool contracts are typed.** A tool schema declares input names,
    types, and defaults, plus the output type. Inputs are checked
    before the call, so a malformed call has no effect. Outputs
    are checked after, so a tool that breaks its promise is
    rejected rather than trusted. Permission (`can use`) and
    contract (schema) are separate declarations, on purpose.
14. **Claims carry their sources.** Evidence is a value, and a claim
    attaches evidence to a value so citations travel through
    computation instead of being reconstructed at the end. A
    derived claim merges its inputs' sources and takes the weakest
    input confidence. Reporting renders numbered citations, and an
    uncited claim is marked as uncited, never presented as sourced.
15. **Context policy is declared before it fills.** A context block
    states a token limit and which categories are kept verbatim,
    summarised, or dropped. Compaction follows the declaration.
    Kept entries are never lost silently: if they alone exceed the
    limit, the program fails loudly instead.
16. **Time is a budget too.** Tools, steps, delegated tasks, and
    the program itself carry wall-clock limits, and the nearest
    deadline wins. A timeout means Soul stops waiting; it never
    claims host work was cancelled when it may still finish.
17. **Compiled means the same program.** The Python compiler emits
    real control flow over the same runtime primitives the
    interpreter uses, runs the checker before emitting anything,
    and is held to identical output and trace by differential
    tests. Compilation is never a way around a grant.
18. **The checker is everywhere the program is written.** The
    language server runs the same audit in the editor, live, with
    the same codes and repair hints, so an agent or a human sees
    a missing grant while typing rather than at run time.

## Syntax (implemented; plan/step/delegate v0.2, schemas v0.3, evidence v0.4, context v0.5, timeouts v0.6)

    goal "what success looks like"
    can use web.search, files.read      # grants, wildcards: web.*
    cannot spend, send                  # overrides any grant
    budget steps 5000

    let name = value                    # define
    set name = value                    # reassign
    say expression                      # output

    if condition { ... } else { ... }
    repeat 3 times { ... }
    while condition { ... }

    fn name(a, b) { return a + b }

    tool web.search("query", limit=5)   # capability-checked call
    tool web.search {                   # schema declaration
        input query: text, limit: number = 3
        output list<text>
    }
    remember topic = value              # persistent memory write
    recall topic                        # memory read, none if absent

    let b = believe value confidence 0.8 because "source"
    b.value   b.confidence   b.source

    ensure condition else "what went wrong"
    approve "Send the email" { ... }

    let src = evidence "Listing" at "example.com/book" quote "Live now"
    let live = claim "Book One is live" supported by src confidence 0.95
    ensure cited live else "needs a source"
    report live, other_claim

    context limit 4000 tokens {
        keep decisions, constraints
        summarise findings
        drop raw
    }
    note decisions "Ship on Tuesday."
    compact context
    say context brief

    budget time 30 seconds
    step "Search" timeout 10 seconds retry 1 { ... } fallback { ... }
    let report = delegate "Research" timeout 2 minutes

    can delegate                        # delegation is its own grant
    plan "Research and summarise" {
        step "Gather findings" retry 2 within 500 steps {
            ...
        } fallback {
            ...
        }
        step "Ask a child agent" {
            let report = delegate "Summarise this" can use text.upper budget steps 5000
        }
    }

Values: numbers, strings, true, false, none, lists `[1, 2]`, maps
`{key: value}`, beliefs, functions. Operators: `+ - * / %`,
`== != < > <= >=`, `and or not`. Indexing `xs[0]`, fields `map.key`,
`list.length`. String `+` concatenates and preserves a belief's
confidence and source in the text.

## Plan, step, and delegate semantics

Steps run in order and share the enclosing scope, so a value bound
in one step is visible in the next. `retry N` means up to N extra
attempts after the first failure. If every attempt fails and a
`fallback` block exists, the fallback runs; if it succeeds, the
step counts as recovered and the plan continues. If there is no
fallback, or the fallback also fails, the original structured error
propagates with the plan and step names attached.

Retry re-runs the whole step, including any tool calls already made
in that attempt. Steps with side effects that must not repeat
(sending, spending) belong in their own step without retry, behind
an `approve` gate. Retry is for work that is safe to attempt again,
such as fetching or computing.

`within N steps` caps the execution steps a single attempt may use.
Exceeding it fails the step with `E_STEP_BUDGET_EXCEEDED`, which
retry and fallback handle like any other failure. The program-wide
`budget steps` still applies on top.

`delegate "task" can use a, b budget steps N` is an expression; its
value is whatever the host's delegate handler returns. Both clauses
are optional: with no `can use`, the child receives no capabilities
at all; with no budget, it receives 10000 steps, still capped by
the parent's remaining budget. Requesting a capability the parent
does not hold fails with `E_CAPABILITY_SUBSET` before the child
starts. Wildcards follow the same rule: a parent holding `web.*`
may pass `web.search`, but a parent holding only `web.search` may
not pass `web.*`. Delegation depth is capped (default 3). With no
host handler registered, delegate fails with
`E_DELEGATE_UNAVAILABLE` rather than pretending a child ran.

Every plan, step attempt, fallback, recovery, and delegation is a
trace event, so a run can be audited step by step after the fact.

## Typed tool schema semantics

Types are `text`, `number`, `bool`, `none`, `any`, `list`, `map`,
`belief`, `evidence`, and `claim`. `list`, `map`, `belief`, and
`claim` take a parameter: `list<text>`, `map<number>`,
`belief<text>`, `claim<text>`. A trailing `?` makes a
type optional, meaning the value or `none`: `text?`, `list<text>?`.
A bool is not a number, even though some host languages blur that.

A schema declaration names the tool, its inputs with types and
optional defaults, and its output type:

    tool web.search {
        input query: text, limit: number = 3
        output list<text>
        timeout 5 seconds
    }

At call time, positional arguments bind to inputs in order, named
arguments bind by name, and defaults fill the rest. Missing,
unknown, duplicate, or excess inputs fail with `E_TOOL_INPUT`. A
wrong argument type fails with `E_TOOL_INPUT_TYPE` before the tool
is invoked, so the bad call has no side effect. A result that does
not match the output type fails with `E_TOOL_OUTPUT_TYPE`; inside a
step, retry and fallback handle it like any other failure. The
host function receives its inputs as keyword arguments by input
name.

Schemas come from three places, and they must agree: the program
declares one, the host supplies one through the embedding API, or
the tool is a built-in with a fixed schema. A program declaration
that disagrees with a host or built-in contract fails with
`E_SCHEMA_MISMATCH`, naming what the host expects. Declaring a
schema does not grant permission to call the tool; `can use` is
still required. Tools with no schema anywhere keep the original
untyped call behavior, so hosts can adopt schemas one tool at a
time.

The checker validates call shape and literal argument types against
known schemas without running anything. Declaring a schema in the
program tells the checker the host provides that tool. Non-literal
arguments are checked at call time.

## Evidence and claim semantics

`evidence "Title" at "locator"` creates a source. The locator is
where the source lives: a URL, a file, a dashboard, an internal
record. An optional `quote "..."` records the exact words relied
on. Title, locator, and quote must be non-empty text.

`claim value supported by source` attaches evidence to a value,
with an optional `confidence` from 0 to 1. Several sources may be
listed, separated by commas. A source may be an evidence value, a
list of evidence, or another claim, whose sources are inherited.
Supporting a claim with anything else, such as a plain string
naming a source, fails with `E_EVIDENCE_TYPE`, in the checker when
the mistake is a literal and at run time otherwise. A claim made
from a belief inherits the belief's confidence, and the belief's
source becomes an evidence entry alongside the declared sources.

Citations propagate. Arithmetic, text combination, negation,
indexing, and field access on a claim produce a claim carrying the
same sources. Combining two claims merges their sources,
deduplicated by title, locator, and quote, and the derived
confidence is the weakest input confidence: derivation never
manufactures certainty. Comparisons return plain booleans; a
decision is not a claim. Claim fields are `.value`, `.confidence`,
`.evidence`, and `.cited`. Evidence fields are `.title`,
`.locator`, and `.quote`. `cited x` is true when x is a claim with
at least one source, so `ensure cited x` gates output on
provenance.

`report a, b` renders each value on its own line. Claims get
numbered citation markers and a source list follows, deduplicated
across the whole report. A claim with no sources is marked
`[uncited]`. A list argument is flattened, so a list of claims
reports as one bibliography. Bind claims to variables before
reporting them: inside a report list, a comma after
`supported by` belongs to the claim's source list.

Claims and evidence survive `remember` and `recall`, including
across runs through the JSON memory file, where they are stored in
a tagged form and revived on load. Tool schemas may declare
`output claim<text>` or `output evidence`; a host tool returning a
bare value where a claim was promised is rejected like any other
contract break. Hosts construct `Claim` and `Evidence` values
through the embedding API.

`evidence`, `claim`, and `cited` are reserved words. `supported`,
`by`, `at`, `quote`, and `report` are contextual, so existing
programs using them as variable names keep working.

## Context block semantics

A context block declares a token limit and a policy per category:
`keep`, `summarise` (or `summarize`), or `drop`. Each category has
exactly one policy; declaring two fails with `E_CONTEXT_POLICY`.
Categories with no declared policy default to summarise, the safe
middle: never dropped outright, never pinned forever.

`note category value` adds an entry. Noting a claim writes its
sources into the context text, so citations survive compaction.
Compaction runs automatically when a note pushes the total over
the limit, and on `compact context`. The order is fixed:

1. Drop-policy entries are removed, oldest first, until the total
   fits or none remain. While there is room, they are held; they
   are working material, first to go under pressure.
2. Summarise-policy entries are grouped by category. Each group is
   replaced by one summary entry, sharing the remaining budget
   after kept entries. A host summarizer, when registered,
   receives the category, the entry texts, and a target token
   count. Without one, a deterministic extractive fallback keeps
   the opening of each entry and labels itself an extractive
   summary. It does not pretend to understand the material.
   Summaries that still exceed their share are truncated, and the
   truncation is traced.
3. Keep-policy entries are never dropped or summarised. If they
   alone exceed the limit, compaction fails with
   `E_CONTEXT_OVERFLOW`, naming the fix. Losing a decision or a
   constraint silently is the failure this design exists to
   prevent.

`context brief` renders the held entries with their policies and
the token total. `context tokens` and `context entries` are values
for checks such as `ensure context tokens <= 4000`. Token counting
is a deterministic estimate of four characters per token unless
the host supplies a real tokenizer through the embedding API. The
estimate is labelled as an estimate wherever it matters: Soul does
not claim to know a model's tokenizer.

Context is working state for the run. It is not persisted
automatically; a program that wants a brief to survive writes
`remember brief = context brief`. A delegated child receives the
parent's current context brief in its host context, so handing work
down does not mean starting blind.

`context`, `note`, and `compact` are contextual words, so existing
programs using them as variable names keep working.

## Timeout semantics

Durations are written as a count and a unit: `500 milliseconds`,
`5 seconds`, `2 minutes`. Timeouts exist at four levels:

- A tool schema declares `timeout 5 seconds` as part of its
  contract. Host schemas carry the same field, and a declaration
  that disagrees with the host contract is a schema mismatch.
- A step declares `timeout 10 seconds` alongside `retry` and
  `within`. It bounds the whole attempt, including pure Soul
  code, and each retry gets a fresh allowance. The fallback is
  recovery, so the step timeout does not govern it; the program
  time budget still does.
- `budget time 30 seconds` bounds the program from the moment the
  statement runs, alongside the step budget.
- A delegate call declares `timeout 2 minutes` for the child task.
  The host summarizer used by context compaction is bounded by
  the enclosing step and program deadlines.

The nearest deadline wins. A tool call inside a step inside a
program waits at most until the soonest of its schema timeout, the
step deadline, and the program deadline, and the error code names
which limit fired: `E_TOOL_TIMEOUT`, `E_STEP_TIMEOUT`,
`E_DELEGATE_TIMEOUT`, or `E_TIME_BUDGET_EXCEEDED`. Retry and
fallback handle timeouts like any other failure. Waiting for human
approval pauses deadlines; that wait is not agent work.

A timeout means Soul stops waiting. Host code runs in a thread
Soul cannot kill, so the work may still finish in the background,
and the error says so plainly. A fallback must not assume the tool
had no effect, and retrying a side effect after a timeout is a
decision for the program author, not a default. Host tools and
delegate handlers that accept a `cancel` argument receive an event
that is set on timeout, so cooperative work can stop itself.
Hosts needing hard cancellation should run tools in a separate
process and terminate it. Soul does not pretend otherwise.

Timeouts are traced with the limit and the elapsed time, so a run
shows where time went and which deadline fired.

## Built-in tools

Granted like any other tool, denied until named: `text.upper`,
`text.lower`, `text.length`, `text.contains`, `list.length`,
`list.join`, `time.today`, `json.encode`, `json.decode`. Every
built-in carries a typed schema.

Real capabilities (web, files, mail, payments) are registered by the
host program. Soul itself has no network, file, or shell access.
That is deliberate: the language cannot exceed what the host hands
it, and the program text declares what it intends to use.

## Checking before running

`soul.py check program.soul` parses the program and audits every
tool call and delegate against the grants declared before it,
without executing anything. Grants belong near the top of the
program, before use, and the checker enforces that order. An agent
writes, checks, repairs from the structured errors, and only then
runs. This is the write-check-repair loop Soul is designed around.

## Compiler semantics

`soul.py compile program.soul -o program.py` compiles Soul to
readable Python. Statements become Python statements, blocks
become Python blocks with child scopes, functions and steps become
nested Python functions, and expressions become Python expressions.
Effects and value semantics, meaning tool calls, delegation,
claims, context, approval, budgets, and timeouts, call the same
runtime primitives the interpreter calls. There is one definition
of what a tool call does, shared by both paths, rather than two
implementations kept in agreement by hope.

Compilation runs the checker first and refuses a program that
fails the capability or schema audit, reporting every problem.
`--no-check` skips the audit for hosts that check elsewhere; the
runtime still enforces grants at call time either way. Compiled
errors keep their Soul error code, line, and hint. Schema defaults
compile to thunks evaluated at call time, matching interpreter
semantics.

The generated module imports the Soul runtime and needs `soul.py`
on the Python path. It is not a standalone binary. That is a
deliberate boundary: capabilities, host tools, tracing, and
deadlines belong to the runtime and the host, not to generated
code pretending to be self-contained. A host imports the compiled
module and calls `run(...)` with the same arguments as
`run_source`.

Equivalence is tested, not asserted. Differential tests run every
example and a feature program through both paths and require
identical output and identical trace event sequences.

## Language server semantics

`soul.py lsp` runs a Language Server Protocol server over stdio
with standard Content-Length framing. It advertises full document
sync, hover, completion, definition, and document symbols.

Diagnostics are published on open and on every change, produced
by the same `check_source` audit behind `soul.py check` and the
compiler gate. A missing grant, a schema mismatch, a literal type
error, or a parse error appears in the editor with its Soul error
code and repair hint. The server never executes the program.

Hover explains keywords, shows built-in tool schemas, and shows
where a name is defined. Completion offers keywords, snippets for
the compound constructs, granted and declared tools, built-in
tools, and names defined in the program. Definition jumps to a
function or variable definition. Document symbols outline the
goal, functions, plans, steps, tool schemas, and context blocks.

Unknown methods return a protocol error rather than crashing the
server. Shutdown and exit follow the protocol, with the exit code
reflecting whether shutdown was requested.

## Roadmap

The original roadmap is complete: interpreter, checker, plans and
delegation, typed schemas, evidence, context blocks, timeouts,
compiler, and language server are all implemented and tested.
What remains is not language machinery. It is proof and reach: a
real agent example running against live tools, and publishing the
project where other people can find it. Both are the owner's
call, not the language's.
