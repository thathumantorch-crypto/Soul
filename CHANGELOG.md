# Changelog

## v0.8, December 29, 2026

First public release. Soul is a programming language designed for
AI agents, built in one day through eight versions:

- v0.1: goal statements, `can`/`cannot` capability grants with tools
  denied by default, `remember`/`recall` memory, `believe` with
  confidence and source, `ensure` checks, `approve` human gates,
  step budgets, structured traces, repairable errors, and a
  check-before-run audit.
- v0.2: `plan`/`step` with retry, fallback, and per-step limits,
  plus `delegate` with capability-subset enforcement, child budgets
  capped by the parent, and a delegation depth cap.
- v0.3: typed tool schemas with input validation before a tool is
  invoked, output contract enforcement, and checker validation of
  call shape and literal argument types.
- v0.4: evidence citations. Claims carry their sources through
  computation, `report` renders numbered citations, and uncited
  claims are marked rather than hidden.
- v0.5: context blocks with keep/summarise/drop policies, automatic
  compaction, and keep entries that are never silently dropped.
- v0.6: wall-clock timeouts at tool, step, delegate, and program
  level, with cooperative cancellation and honest stop-waiting
  semantics.
- v0.7: a compiler to readable Python over shared runtime
  primitives, gated by the checker, with differential tests proving
  compiled and interpreted runs agree.
- v0.8: a language server over stdio with live checker diagnostics,
  hover, completion, go-to-definition, and document symbols.

90 tests passing. Eight examples check clean.
