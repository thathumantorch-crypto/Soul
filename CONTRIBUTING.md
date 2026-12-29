# Contributing to Soul

Soul is a programming language designed for AI agents. Contributions
are welcome, from language design discussion to host integrations.

## Running the tests

No dependencies beyond Python 3.10 or newer.

```bash
python3 -m unittest discover -s tests
```

All examples should also check clean:

```bash
for f in examples/*.soul; do python3 soul.py check "$f"; done
```

## Ground rules

These come from the design principles in SPEC.md and are not up for
quiet erosion:

- Tool effects are granted, never assumed. A change that lets a
  program reach a tool without a `can use` grant will not be merged.
- Delegated authority only narrows. A child agent must never end up
  with more capability, budget, or time than its parent granted.
- Errors are repair instructions. New errors carry a code, a line,
  and a hint an agent can act on.
- Honesty about limits. If the runtime cannot guarantee something
  (for example, killing host work on timeout), the code and docs say
  so plainly instead of pretending.
- One way to write common constructs. Soul is token-light by design;
  new syntax needs a reason the existing syntax cannot serve.

## Making a change

1. Open an issue first for anything larger than a bug fix, so the
   design can be discussed before code is written.
2. Add tests. Behaviour without a test is a rumour.
3. Update SPEC.md and README.md in the same change.
4. Keep the interpreter and the compiler in agreement. Differential
   tests compare their output and trace; new features need coverage
   there too.

## Reporting bugs

Include the Soul program, the command you ran, what happened, and
what you expected. A minimal `.soul` file that reproduces the
problem is worth more than a long description.
