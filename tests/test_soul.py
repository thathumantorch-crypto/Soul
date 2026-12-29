import io
import json
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from soul import (Claim, Evidence, SoulError, SoulLanguageServer,
                  check_source, compile_source, revive_value,
                  run_source)


def run(source, **kwargs):
    lines = []
    kwargs.setdefault("output", lines.append)
    kwargs.setdefault("approve", lambda _: False)
    runtime = run_source(source, **kwargs)
    return runtime, lines


class SoulTests(unittest.TestCase):
    def test_hello_flow(self):
        _, lines = run('goal "x"\nlet a = 2\nsay a + 3')
        self.assertEqual(lines, ["5"])

    def test_function_and_repeat(self):
        _, lines = run("""
            fn double(n) { return n * 2 }
            repeat 2 times { say double(4) }
        """)
        self.assertEqual(lines, ["8", "8"])

    def test_tool_denied_by_default(self):
        with self.assertRaises(SoulError) as ctx:
            run('say tool text.upper("hi")')
        self.assertEqual(ctx.exception.code, "E_CAPABILITY")
        self.assertIn("can use text.upper", ctx.exception.hint)

    def test_tool_granted_and_cannot_overrides(self):
        _, lines = run('can use text.upper\nsay tool text.upper("hi")')
        self.assertEqual(lines, ["HI"])
        with self.assertRaises(SoulError):
            run('can use text.*\ncannot text.upper\n'
                'say tool text.upper("hi")')

    def test_memory_round_trip(self):
        runtime, lines = run('remember topic = "Ordon"\nsay recall topic')
        self.assertEqual(lines, ["Ordon"])
        self.assertEqual(runtime.memory["topic"], "Ordon")

    def test_belief_carries_confidence(self):
        _, lines = run(
            'let b = believe "growing" confidence 0.8 because "trend"\n'
            'say b.confidence\nsay b.source')
        self.assertEqual(lines, ["0.8", "trend"])

    def test_ensure_stops_the_program(self):
        with self.assertRaises(SoulError) as ctx:
            run('ensure 1 == 2 else "math broke"')
        self.assertEqual(ctx.exception.code, "E_ENSURE_FAILED")
        self.assertEqual(ctx.exception.message, "math broke")

    def test_approval_gate_blocks_without_yes(self):
        _, lines = run('approve "Send it" { say "sent" }\nsay "after"')
        self.assertNotIn("sent", lines)
        self.assertIn("after", lines)

    def test_approval_gate_runs_with_yes(self):
        _, lines = run('approve "Send it" { say "sent" }',
                       approve=lambda _: True)
        self.assertEqual(lines, ["sent"])

    def test_budget_stops_runaway_loop(self):
        with self.assertRaises(SoulError) as ctx:
            run("budget steps 50\nwhile true { let x = 1 }")
        self.assertEqual(ctx.exception.code, "E_BUDGET_EXCEEDED")

    def test_host_tool_registration(self):
        _, lines = run(
            'can use web.search\nsay tool web.search("ordon")',
            tools={"web.search": lambda q: f"results for {q}"})
        self.assertEqual(lines, ["results for ordon"])

    def test_check_catches_ungranted_tool_without_running(self):
        problems = check_source('say tool web.search("x")')
        self.assertEqual(len(problems), 1)
        self.assertEqual(problems[0]["error"], "E_CAPABILITY")
        self.assertEqual(check_source(
            'can use text.upper\nsay tool text.upper("x")'), [])

    def test_trace_records_effects(self):
        runtime, _ = run('goal "g"\nremember k = 1\nsay recall k')
        events = [e["event"] for e in runtime.trace]
        self.assertEqual(events, ["goal", "memory_write",
                                  "memory_read", "say"])


class SoulV02Tests(unittest.TestCase):
    def test_plan_steps_share_data(self):
        _, lines = run("""
            plan "P" {
                step "one" { let x = 41 }
                step "two" { say x + 1 }
            }
        """)
        self.assertEqual(lines, ["42"])

    def test_step_retry_recovers_from_flaky_tool(self):
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise RuntimeError("not yet")
            return "ok"

        runtime, lines = run("""
            can use fetch.data
            step "Fetch" retry 2 { say tool fetch.data() }
        """, tools={"fetch.data": flaky})
        self.assertEqual(lines, ["ok"])
        self.assertEqual(calls["n"], 3)
        events = [e["event"] for e in runtime.trace]
        self.assertEqual(events.count("step_attempt_failed"), 2)
        self.assertIn("step_completed", events)

    def test_step_fallback_runs_after_retries(self):
        runtime, lines = run("""
            step "Risky" retry 1 {
                ensure false else "it broke"
            } fallback {
                say "recovered"
            }
            say "after"
        """)
        self.assertEqual(lines, ["recovered", "after"])
        events = [e["event"] for e in runtime.trace]
        self.assertIn("step_fallback", events)
        self.assertIn("step_recovered", events)

    def test_step_failure_names_plan_and_step(self):
        with self.assertRaises(SoulError) as ctx:
            run("""
                plan "Publish" {
                    step "Verify" { ensure false else "bad data" }
                }
            """)
        self.assertEqual(ctx.exception.code, "E_ENSURE_FAILED")
        self.assertEqual(ctx.exception.plan, "Publish")
        self.assertEqual(ctx.exception.step, "Verify")
        self.assertEqual(ctx.exception.to_dict()["step"], "Verify")

    def test_step_within_limit_stops_runaway(self):
        with self.assertRaises(SoulError) as ctx:
            run("""
                step "Loop" within 20 steps {
                    while true { let x = 1 }
                }
            """)
        self.assertEqual(ctx.exception.code, "E_STEP_BUDGET_EXCEEDED")

    def test_delegate_happy_path(self):
        seen = {}

        def handler(task, capabilities, budget, context):
            seen.update(task=task, capabilities=capabilities,
                        budget=budget, depth=context["depth"])
            return "child result"

        runtime, lines = run("""
            can use text.upper
            can delegate
            budget steps 20000
            let report = delegate "Summarise" can use text.upper budget steps 5000
            say report
        """, delegate=handler)
        self.assertEqual(lines, ["child result"])
        self.assertEqual(seen["capabilities"], {"text.upper"})
        self.assertEqual(seen["budget"], 5000)
        self.assertEqual(seen["depth"], 1)
        events = [e["event"] for e in runtime.trace]
        self.assertIn("delegate_started", events)
        self.assertIn("delegate_completed", events)

    def test_delegate_requires_grant(self):
        with self.assertRaises(SoulError) as ctx:
            run('let r = delegate "task"',
                delegate=lambda *a: "x")
        self.assertEqual(ctx.exception.code, "E_CAPABILITY")
        self.assertIn("can delegate", ctx.exception.hint)

    def test_delegate_cannot_exceed_parent_capabilities(self):
        with self.assertRaises(SoulError) as ctx:
            run("""
                can delegate
                let r = delegate "task" can use web.search
            """, delegate=lambda *a: "x")
        self.assertEqual(ctx.exception.code, "E_CAPABILITY_SUBSET")

    def test_delegate_wildcard_subset_rules(self):
        # Parent holds web.*, child may receive web.search.
        _, lines = run("""
            can use web.*
            can delegate
            say delegate "task" can use web.search
        """, tools={"web.search": lambda: "r"},
            delegate=lambda *a: "done")
        self.assertEqual(lines, ["done"])
        # Parent holds only web.search, child may not receive web.*.
        with self.assertRaises(SoulError) as ctx:
            run("""
                can use web.search
                can delegate
                say delegate "task" can use web.*
            """, tools={"web.search": lambda: "r"},
                delegate=lambda *a: "done")
        self.assertEqual(ctx.exception.code, "E_CAPABILITY_SUBSET")

    def test_delegate_budget_capped_by_parent(self):
        with self.assertRaises(SoulError) as ctx:
            run("""
                can delegate
                budget steps 100
                let r = delegate "task" budget steps 5000
            """, delegate=lambda *a: "x")
        self.assertEqual(ctx.exception.code, "E_BUDGET_EXCEEDED")

    def test_delegate_without_host_handler(self):
        with self.assertRaises(SoulError) as ctx:
            run('can delegate\nlet r = delegate "task"')
        self.assertEqual(ctx.exception.code, "E_DELEGATE_UNAVAILABLE")

    def test_check_audits_plan_and_delegate(self):
        problems = check_source("""
            plan "P" {
                step "S" { say tool web.search("x") }
            }
            let r = delegate "task" can use files.read
        """)
        codes = [p["error"] for p in problems]
        self.assertIn("E_CAPABILITY", codes)          # ungranted tool
        self.assertIn("E_CAPABILITY_SUBSET", codes)   # child exceeds
        self.assertEqual(check_source("""
            can use text.upper
            can delegate
            plan "P" {
                step "S" retry 1 { say tool text.upper("x") }
            }
            let r = delegate "task" can use text.upper
        """), [])


class SoulV03Tests(unittest.TestCase):
    SEARCH = """
        can use web.search
        tool web.search {
            input query: text, limit: number = 3
            output list<text>
        }
    """

    def test_schema_call_with_default_and_named_arg(self):
        seen = {}

        def search(query, limit=3):
            seen.update(query=query, limit=limit)
            return ["a", "b"][:limit]

        _, lines = run(self.SEARCH + 'say tool web.search("ordon")',
                       tools={"web.search": search})
        self.assertEqual(seen, {"query": "ordon", "limit": 3})
        self.assertEqual(lines, ["[a, b]"])
        run(self.SEARCH + 'say tool web.search("ordon", limit=1)',
            tools={"web.search": search})
        self.assertEqual(seen["limit"], 1)

    def test_bad_input_type_never_calls_the_tool(self):
        calls = {"n": 0}

        def search(query, limit=3):
            calls["n"] += 1
            return []

        with self.assertRaises(SoulError) as ctx:
            run(self.SEARCH + "say tool web.search(42)",
                tools={"web.search": search})
        self.assertEqual(ctx.exception.code, "E_TOOL_INPUT_TYPE")
        self.assertEqual(calls["n"], 0)

    def test_missing_unknown_and_duplicate_inputs(self):
        search = lambda query, limit=3: []
        for call in ("tool web.search()",
                     'tool web.search("x", sort="new")',
                     'tool web.search("x", query="y")',
                     'tool web.search("x", 1, 2)'):
            with self.assertRaises(SoulError) as ctx:
                run(self.SEARCH + f"say {call}",
                    tools={"web.search": search})
            self.assertEqual(ctx.exception.code, "E_TOOL_INPUT", call)

    def test_output_contract_enforced(self):
        with self.assertRaises(SoulError) as ctx:
            run(self.SEARCH + 'say tool web.search("x")',
                tools={"web.search": lambda query, limit=3: 42})
        self.assertEqual(ctx.exception.code, "E_TOOL_OUTPUT_TYPE")
        self.assertIn("list<text>", ctx.exception.message)

    def test_output_rejection_feeds_step_fallback(self):
        _, lines = run(self.SEARCH + """
            step "Search" {
                say tool web.search("x")
            } fallback {
                say "recovered"
            }
        """, tools={"web.search": lambda query, limit=3: "nope"})
        self.assertEqual(lines, ["recovered"])

    def test_builtin_tools_are_typed(self):
        _, lines = run('can use text.upper\nsay tool text.upper("hi")')
        self.assertEqual(lines, ["HI"])
        with self.assertRaises(SoulError) as ctx:
            run("can use text.upper\nsay tool text.upper(5)")
        self.assertEqual(ctx.exception.code, "E_TOOL_INPUT_TYPE")

    def test_host_supplied_schema(self):
        with self.assertRaises(SoulError) as ctx:
            run('can use files.read\nsay tool files.read(7)',
                tools={"files.read": lambda path: "contents"},
                schemas={"files.read": {
                    "input": {"path": "text"}, "output": "text"}})
        self.assertEqual(ctx.exception.code, "E_TOOL_INPUT_TYPE")

    def test_schema_mismatch_with_host_contract(self):
        with self.assertRaises(SoulError) as ctx:
            run("""
                can use text.upper
                tool text.upper { input text: number output text }
                say tool text.upper("hi")
            """)
        self.assertEqual(ctx.exception.code, "E_SCHEMA_MISMATCH")

    def test_optional_and_nested_types(self):
        _, lines = run("""
            can use profile.get
            tool profile.get {
                input name: text, tags: list<text>?
                output map<number>
            }
            say tool profile.get("greg", tags=none)
        """, tools={"profile.get": lambda name, tags=None:
                   {"books": 3}})
        self.assertEqual(lines, ["{books: 3}"])
        with self.assertRaises(SoulError) as ctx:
            run("""
                can use profile.get
                tool profile.get {
                    input name: text, tags: list<text>?
                    output map<number>
                }
                say tool profile.get("greg", tags=["ok", 5])
            """, tools={"profile.get": lambda name, tags=None: {}})
        self.assertEqual(ctx.exception.code, "E_TOOL_INPUT_TYPE")

    def test_bool_is_not_a_number(self):
        with self.assertRaises(SoulError) as ctx:
            run(self.SEARCH + 'say tool web.search("x", limit=true)',
                tools={"web.search": lambda query, limit=3: []})
        self.assertEqual(ctx.exception.code, "E_TOOL_INPUT_TYPE")

    def test_checker_catches_literal_type_and_shape(self):
        problems = check_source(self.SEARCH +
                                "say tool web.search(42)")
        self.assertEqual([p["error"] for p in problems],
                         ["E_TOOL_INPUT_TYPE"])
        problems = check_source(self.SEARCH + "say tool web.search()")
        self.assertEqual([p["error"] for p in problems],
                         ["E_TOOL_INPUT"])
        # A declared schema tells the checker the host provides it,
        # and a well formed call checks clean.
        self.assertEqual(check_source(
            self.SEARCH + 'say tool web.search("x", limit=2)'), [])

    def test_unknown_type_rejected_with_hint(self):
        with self.assertRaises(SoulError) as ctx:
            run("tool web.search { input query: string "
                "output list<text> }")
        self.assertEqual(ctx.exception.code, "E_UNKNOWN_TYPE")
        self.assertIn("text", ctx.exception.hint)


class SoulV04Tests(unittest.TestCase):
    def test_report_renders_numbered_citations(self):
        _, lines = run("""
            let listing = evidence "Listing" at "example.com/book" quote "Live now"
            let dash = evidence "Dashboard" at "example.com/dash"
            let live = claim "Book One is live" supported by listing, dash confidence 0.95
            report live
        """)
        self.assertEqual(lines, [
            "Book One is live (confidence 0.95) [1][2]",
            "",
            "Sources:",
            '[1] Listing <example.com/book> "Live now"',
            "[2] Dashboard <example.com/dash>",
        ])

    def test_sources_dedupe_across_claims(self):
        _, lines = run("""
            let src = evidence "Listing" at "example.com/book"
            let a = claim "A" supported by src
            let b = claim "B" supported by src
            report a, b
        """)
        self.assertEqual(lines, [
            "A [1]", "B [1]", "", "Sources:",
            "[1] Listing <example.com/book>",
        ])

    def test_uncited_claim_is_marked(self):
        _, lines = run("""
            let src = evidence "Listing" at "example.com/book"
            let a = claim "A" supported by src
            report a, recall guess
            say cited a
            say cited recall guess
        """, memory={"guess": Claim("A film deal is likely", [], 0.2)})
        self.assertIn("A film deal is likely (confidence 0.20) "
                      "[uncited]", lines)
        self.assertIn("true", lines)
        self.assertIn("false", lines)

    def test_citations_propagate_through_computation(self):
        runtime, lines = run("""
            let src = evidence "Count" at "example.com/count"
            let followers = claim 40 supported by src confidence 0.9
            let doubled = followers * 2
            say doubled.value
            say doubled.confidence
            report doubled
        """)
        self.assertEqual(lines[0], "80")
        self.assertEqual(lines[1], "0.9")
        self.assertIn("80 (confidence 0.90) [1]", lines)

    def test_derived_confidence_is_the_weakest_input(self):
        _, lines = run("""
            let s1 = evidence "One" at "example.com/1"
            let s2 = evidence "Two" at "example.com/2"
            let a = claim "A" supported by s1 confidence 0.95
            let b = claim "B" supported by s2 confidence 0.6
            let both = a + " and " + b
            say both.confidence
            say both.evidence.length
            report both
        """)
        self.assertEqual(lines[0], "0.6")
        self.assertEqual(lines[1], "2")
        self.assertIn("A and B (confidence 0.60) [1][2]", lines)

    def test_claim_requires_real_evidence(self):
        with self.assertRaises(SoulError) as ctx:
            run('let a = claim "A" supported by "some blog"')
        self.assertEqual(ctx.exception.code, "E_EVIDENCE_TYPE")
        problems = check_source('let a = claim "A" supported by "x"')
        self.assertEqual([p["error"] for p in problems],
                         ["E_EVIDENCE_TYPE"])

    def test_evidence_fields_and_validation(self):
        _, lines = run("""
            let src = evidence "Listing" at "example.com/book" quote "Live"
            say src.title
            say src.locator
            say src.quote
        """)
        self.assertEqual(lines, ["Listing", "example.com/book",
                                 "Live"])
        with self.assertRaises(SoulError) as ctx:
            run('let src = evidence "" at "example.com"')
        self.assertEqual(ctx.exception.code, "E_EVIDENCE_TYPE")

    def test_ensure_cited_gates_uncited_claims(self):
        with self.assertRaises(SoulError) as ctx:
            run("""
                let src = evidence "Listing" at "example.com/book"
                let a = claim "A" supported by src
                ensure cited a.value else "needs a source"
            """)
        self.assertEqual(ctx.exception.code, "E_ENSURE_FAILED")

    def test_claim_survives_memory_round_trip(self):
        runtime, _ = run("""
            let src = evidence "Listing" at "example.com/book"
            remember launch = claim "Live" supported by src confidence 0.9
        """)
        from soul import _plain
        revived = revive_value(_plain(runtime.memory))
        claim = revived["launch"]
        self.assertIsInstance(claim, Claim)
        self.assertEqual(claim.value, "Live")
        self.assertEqual(claim.evidence[0].locator,
                         "example.com/book")
        _, lines = run("report recall launch", memory=revived)
        self.assertIn("Live (confidence 0.90) [1]", lines)

    def test_tool_schema_evidence_and_claim_types(self):
        def fetch(topic):
            return Claim("found it",
                         [Evidence("Listing", "example.com/book")],
                         0.9)

        _, lines = run("""
            can use research.fetch
            tool research.fetch {
                input topic: text
                output claim<text>
            }
            let result = tool research.fetch("ordon")
            report result
        """, tools={"research.fetch": fetch})
        self.assertIn("found it (confidence 0.90) [1]", lines)
        with self.assertRaises(SoulError) as ctx:
            run("""
                can use research.fetch
                tool research.fetch {
                    input topic: text
                    output claim<text>
                }
                say tool research.fetch("ordon")
            """, tools={"research.fetch": lambda topic: "bare text"})
        self.assertEqual(ctx.exception.code, "E_TOOL_OUTPUT_TYPE")

    def test_claim_from_belief_keeps_source(self):
        _, lines = run("""
            let src = evidence "Listing" at "example.com/book"
            let b = believe "growing" confidence 0.8 because "trend"
            let a = claim b supported by src
            say a.value
            say a.confidence
            say a.evidence.length
        """)
        self.assertEqual(lines, ["growing", "0.8", "2"])

    def test_report_still_works_as_a_variable_name(self):
        _, lines = run("""
            let report = "child result"
            let at = 3
            say report
            say at
        """)
        self.assertEqual(lines, ["child result", "3"])

    def test_report_trace_counts_uncited(self):
        runtime, lines = run("""
            let src = evidence "Listing" at "example.com/book"
            let a = claim "A" supported by src
            report a, "plain line"
        """)
        report_events = [e for e in runtime.trace
                         if e["event"] == "report"]
        self.assertEqual(report_events[0]["sources"], 1)
        self.assertEqual(report_events[0]["uncited"], 0)


class SoulV05Tests(unittest.TestCase):
    def test_context_brief_and_tokens(self):
        _, lines = run("""
            context limit 500 tokens {
                keep decisions
                summarise findings
                drop raw
            }
            note decisions "Ship on Tuesday."
            note findings "Growth continued."
            say context entries
            say context brief
        """)
        self.assertEqual(lines[0], "2")
        self.assertIn("[keep decisions] Ship on Tuesday.", lines[1])
        self.assertIn("[summarise findings] Growth continued.",
                      lines[1])

    def test_drop_policy_goes_first_under_pressure(self):
        runtime, lines = run("""
            context limit 60 tokens {
                keep decisions
                drop raw
            }
            note decisions "Ship on Tuesday evening."
            repeat 6 times {
                note raw "Raw page text with navigation and footers and cookie notices everywhere."
            }
            say context brief
        """)
        self.assertIn("Ship on Tuesday evening.", lines[0])
        self.assertLessEqual(runtime.context_tokens(), 60)
        events = [e["event"] for e in runtime.trace]
        self.assertIn("context_compacted", events)

    def test_summarise_policy_compacts_findings(self):
        runtime, lines = run("""
            context limit 40 tokens {
                keep decisions
                summarise findings
            }
            note decisions "Ship on Tuesday."
            note findings "The listing shows the book live and enrolled in the programme today."
            note findings "Follower growth continued all week with strong quote card response."
            note findings "Two reader groups allow promo after genuine participation first."
            compact context
            say context brief
        """)
        self.assertLessEqual(runtime.context_tokens(), 40)
        self.assertIn("Ship on Tuesday.", lines[0])
        self.assertIn("[summary findings]", lines[0])
        self.assertIn("extractive summary of 3 findings entries",
                      lines[0])

    def test_host_summarizer_is_used(self):
        seen = {}

        def summarizer(category, texts, target_tokens):
            seen.update(category=category, count=len(texts),
                        target=target_tokens)
            return "Host summary of the findings."

        _, lines = run("""
            context limit 30 tokens {
                keep decisions
                summarise findings
            }
            note decisions "Ship on Tuesday."
            note findings "A long finding about the listing and its enrolment status today."
            note findings "Another long finding about follower growth and quote cards."
            compact context
            say context brief
        """, summarizer=summarizer)
        self.assertEqual(seen["category"], "findings")
        self.assertEqual(seen["count"], 2)
        self.assertIn("Host summary of the findings.", lines[0])

    def test_keep_entries_are_never_dropped_silently(self):
        with self.assertRaises(SoulError) as ctx:
            run("""
                context limit 10 tokens {
                    keep decisions
                    summarise findings
                }
                note decisions "This decision is far too long to fit in ten tokens of context."
            """)
        self.assertEqual(ctx.exception.code, "E_CONTEXT_OVERFLOW")
        self.assertIn("never dropped silently", ctx.exception.hint)

    def test_unknown_category_defaults_to_summarise(self):
        _, lines = run("""
            context limit 500 tokens { keep decisions }
            note misc "Something worth holding."
            say context brief
        """)
        self.assertIn("[summarise misc] Something worth holding.",
                      lines[0])

    def test_conflicting_policy_rejected(self):
        with self.assertRaises(SoulError) as ctx:
            run("""
                context {
                    keep findings
                    drop findings
                }
            """)
        self.assertEqual(ctx.exception.code, "E_CONTEXT_POLICY")

    def test_summarize_spelling_accepted(self):
        _, lines = run("""
            context limit 500 tokens { summarize findings }
            note findings "Growth continued."
            say context brief
        """)
        self.assertIn("[summarise findings]", lines[0])

    def test_claim_note_keeps_its_sources_in_context(self):
        _, lines = run("""
            context limit 500 tokens { keep findings }
            let src = evidence "Listing" at "example.com/book"
            note findings claim "Book One is live" supported by src
            say context brief
        """)
        self.assertIn("Book One is live", lines[0])
        self.assertIn("[source: Listing <example.com/book>]",
                      lines[0])

    def test_context_tokens_in_ensure(self):
        _, lines = run("""
            context limit 100 tokens { keep decisions }
            note decisions "Ship it."
            ensure context tokens <= 100 else "over limit"
            say "within limit"
        """)
        self.assertEqual(lines, ["within limit"])

    def test_delegate_receives_context_brief(self):
        seen = {}

        def handler(task, capabilities, budget, context):
            seen["brief"] = context["context_brief"]
            return "done"

        run("""
            can delegate
            budget steps 20000
            context limit 500 tokens { keep decisions }
            note decisions "Ship on Tuesday."
            say delegate "Summarise" budget steps 1000
        """, delegate=handler)
        self.assertIn("Ship on Tuesday.", seen["brief"])

    def test_context_words_still_work_as_variables(self):
        _, lines = run("""
            let note = "a variable"
            let context = "another variable"
            say note
            say context
        """)
        self.assertEqual(lines, ["a variable", "another variable"])


class SoulV06Tests(unittest.TestCase):
    SEARCH = """
        can use web.search
        tool web.search {
            input query: text
            output list<text>
            timeout 100 milliseconds
        }
    """

    def test_schema_timeout_stops_waiting(self):
        def slow(query):
            time.sleep(2)
            return ["late"]

        started = time.monotonic()
        with self.assertRaises(SoulError) as ctx:
            run(self.SEARCH + 'say tool web.search("x")',
                tools={"web.search": slow})
        elapsed = time.monotonic() - started
        self.assertEqual(ctx.exception.code, "E_TOOL_TIMEOUT")
        self.assertLess(elapsed, 1.0)
        self.assertIn("may still finish in the background",
                      ctx.exception.message)

    def test_fast_tool_within_timeout(self):
        _, lines = run(self.SEARCH + 'say tool web.search("x")',
                       tools={"web.search": lambda query: ["ok"]})
        self.assertEqual(lines, ["[ok]"])

    def test_timeout_feeds_step_fallback(self):
        _, lines = run(self.SEARCH + """
            step "Search" {
                say tool web.search("x")
            } fallback {
                say "recovered"
            }
        """, tools={"web.search":
                    lambda query: time.sleep(2) or ["late"]})
        self.assertEqual(lines, ["recovered"])

    def test_cancel_event_reaches_cooperative_tool(self):
        seen = {}

        def cooperative(query, cancel=None):
            seen["cancel"] = cancel
            for _ in range(100):
                if cancel is not None and cancel.is_set():
                    seen["stopped"] = True
                    return ["cancelled"]
                time.sleep(0.01)
            return ["late"]

        with self.assertRaises(SoulError):
            run(self.SEARCH + 'say tool web.search("x")',
                tools={"web.search": cooperative})
        time.sleep(0.1)
        self.assertIsNotNone(seen["cancel"])
        self.assertTrue(seen["cancel"].is_set())
        self.assertTrue(seen.get("stopped"))

    def test_step_timeout_bounds_pure_soul_code(self):
        with self.assertRaises(SoulError) as ctx:
            run("""
                budget steps 100000000
                step "Loop" timeout 100 milliseconds {
                    while true { let x = 1 }
                }
            """)
        self.assertEqual(ctx.exception.code, "E_STEP_TIMEOUT")
        self.assertEqual(ctx.exception.step, "Loop")

    def test_step_timeout_bounds_tool_call(self):
        with self.assertRaises(SoulError) as ctx:
            run("""
                can use web.search
                step "Search" timeout 100 milliseconds {
                    say tool web.search("x")
                }
            """, tools={"web.search":
                        lambda query: time.sleep(2) or ["late"]})
        self.assertEqual(ctx.exception.code, "E_STEP_TIMEOUT")

    def test_program_time_budget(self):
        with self.assertRaises(SoulError) as ctx:
            run("""
                budget steps 100000000
                budget time 100 milliseconds
                while true { let x = 1 }
            """)
        self.assertEqual(ctx.exception.code,
                         "E_TIME_BUDGET_EXCEEDED")

    def test_delegate_timeout(self):
        def slow_child(task, capabilities, budget, context):
            time.sleep(2)
            return "late"

        started = time.monotonic()
        with self.assertRaises(SoulError) as ctx:
            run("""
                can delegate
                budget steps 20000
                say delegate "Research" timeout 100 milliseconds
            """, delegate=slow_child)
        self.assertEqual(ctx.exception.code, "E_DELEGATE_TIMEOUT")
        self.assertLess(time.monotonic() - started, 1.0)

    def test_approval_wait_pauses_deadlines(self):
        def slow_approve(description):
            time.sleep(0.3)
            return True

        _, lines = run("""
            budget time 200 milliseconds
            approve "Send it" { say "sent" }
            say "done"
        """, approve=slow_approve)
        self.assertEqual(lines, ["sent", "done"])

    def test_host_schema_timeout_and_mismatch(self):
        with self.assertRaises(SoulError) as ctx:
            run('can use web.search\nsay tool web.search("x")',
                tools={"web.search":
                       lambda query: time.sleep(2) or []},
                schemas={"web.search": {
                    "input": {"query": "text"},
                    "output": "list<text>", "timeout": 0.1}})
        self.assertEqual(ctx.exception.code, "E_TOOL_TIMEOUT")
        with self.assertRaises(SoulError) as ctx:
            run("""
                can use web.search
                tool web.search {
                    input query: text
                    output list<text>
                    timeout 5 seconds
                }
            """, schemas={"web.search": {
                "input": {"query": "text"},
                "output": "list<text>", "timeout": 1}})
        self.assertEqual(ctx.exception.code, "E_SCHEMA_MISMATCH")

    def test_duration_units_and_bad_unit(self):
        _, lines = run("""
            can use web.search
            tool web.search {
                input query: text
                output list<text>
                timeout 2 minutes
            }
            say tool web.search("x")
        """, tools={"web.search": lambda query: ["ok"]})
        self.assertEqual(lines, ["[ok]"])
        with self.assertRaises(SoulError) as ctx:
            run("""
                step "S" timeout 5 fortnights { say "x" }
            """)
        self.assertEqual(ctx.exception.code, "E_SYNTAX")
        self.assertIn("milliseconds", ctx.exception.hint)


def run_compiled(source, **kwargs):
    lines = []
    kwargs.setdefault("output", lines.append)
    kwargs.setdefault("approve", lambda _: True)
    namespace = {}
    exec(compile_source(source), namespace)
    runtime = namespace["run"](**kwargs)
    return runtime, lines


class SoulV07Tests(unittest.TestCase):
    def test_compiled_hello_matches_interpreted(self):
        source = """
            goal "Greet"
            fn greet(name) { return "Hello, " + name }
            let message = greet("Greg")
            say message
            repeat 2 times { say "Soul is awake." }
        """
        _, interpreted = run(source)
        _, compiled = run_compiled(source)
        self.assertEqual(compiled, interpreted)

    def test_all_examples_match_interpreted(self):
        examples = Path(__file__).resolve().parent.parent / "examples"
        host = {
            "tools": {"web.search":
                      lambda query, limit=3: ["result one",
                                              "result two"]},
            "delegate": lambda task, caps, budget, context:
                "child summary",
            "approve": lambda _: True,
        }
        for path in sorted(examples.glob("*.soul")):
            with self.subTest(example=path.name):
                source = path.read_text(encoding="utf-8")
                runtime_i, lines_i = run(source, **host)
                runtime_c, lines_c = run_compiled(source, **host)
                self.assertEqual(lines_c, lines_i)
                self.assertEqual(
                    [e["event"] for e in runtime_c.trace],
                    [e["event"] for e in runtime_i.trace])

    def test_compiled_feature_program(self):
        source = """
            goal "Exercise the compiler"
            can use web.search
            budget steps 20000
            budget time 30 seconds
            tool web.search {
                input query: text, limit: number = default_limit
                output list<text>
                timeout 5 seconds
            }
            let default_limit = 2
            context limit 200 tokens {
                keep decisions
                summarise findings
                drop raw
            }
            note decisions "Ship the compiled build."
            let counter = 0
            fn bump(amount) {
                set counter = counter + amount
                return counter
            }
            plan "Work" {
                step "Search" timeout 5 seconds {
                    let results = tool web.search("Ordon")
                    note findings results
                    say bump(2)
                } fallback {
                    say "fallback ran"
                }
            }
            let src = evidence "Listing" at "example.com/book"
            let live = claim "Book One is live" supported by src confidence 0.9
            ensure cited live else "needs a source"
            report live
            while counter < 3 { say bump(1) }
            if counter == 3 { say "counter reached three" }
            remember shipped = live
            say context brief
        """
        host = {"tools": {"web.search":
                          lambda query, limit=3:
                              [f"{query} x{limit}"]}}
        runtime_i, lines_i = run(source, **host)
        runtime_c, lines_c = run_compiled(source, **host)
        self.assertEqual(lines_c, lines_i)
        self.assertIn("Ordon x2", "\n".join(lines_c))
        self.assertEqual(
            [e["event"] for e in runtime_c.trace],
            [e["event"] for e in runtime_i.trace])

    def test_compile_refuses_ungranted_tool(self):
        with self.assertRaises(SoulError) as ctx:
            compile_source('say tool web.search("x")')
        self.assertEqual(ctx.exception.code, "E_CAPABILITY")
        self.assertTrue(ctx.exception.problems)

    def test_no_check_still_enforced_at_runtime(self):
        python_source = compile_source(
            'say tool web.search("x")', check=False)
        namespace = {}
        exec(python_source, namespace)
        with self.assertRaises(SoulError) as ctx:
            namespace["run"](output=lambda _: None)
        self.assertEqual(ctx.exception.code, "E_CAPABILITY")

    def test_compiled_output_is_real_python_not_embedded_ast(self):
        python_source = compile_source("""
            let total = 0
            repeat 3 times { set total = total + 1 }
            if total == 3 { say "three" }
        """)
        self.assertIn("for _ in range", python_source)
        self.assertIn("if truthy", python_source)
        self.assertNotIn("parse(", python_source)
        compile(python_source, "<compiled soul>", "exec")

    def test_compiled_errors_keep_code_and_line(self):
        with self.assertRaises(SoulError) as ctx:
            run_compiled('say "start"\nensure false else "no"')
        self.assertEqual(ctx.exception.code, "E_ENSURE_FAILED")
        self.assertEqual(ctx.exception.line, 2)

    def test_compiled_approve_denied_skips_block(self):
        _, lines = run_compiled(
            'approve "Send it" { say "sent" }\nsay "done"',
            approve=lambda _: False)
        self.assertEqual(lines, ["Not approved, skipped: Send it",
                                 "done"])


class SoulV08Tests(unittest.TestCase):
    URI = "file:///tmp/program.soul"
    PROGRAM = (
        'goal "Search safely"\n'
        "can use web.search, text.upper\n"
        "tool web.search {\n"
        "    input query: text\n"
        "    output list<text>\n"
        "    timeout 5 seconds\n"
        "}\n"
        "fn greet(name) { return name }\n"
        'plan "Work" {\n'
        '    step "Search" {\n'
        '        say greet("Greg")\n'
        "    }\n"
        "}\n"
    )

    def open_server(self, text=None):
        server = SoulLanguageServer()
        server.handle({"id": 1, "method": "initialize",
                       "params": {}})
        responses = server.handle({
            "method": "textDocument/didOpen",
            "params": {"textDocument": {
                "uri": self.URI,
                "text": self.PROGRAM if text is None else text}}})
        return server, responses

    def test_initialize_advertises_capabilities(self):
        server = SoulLanguageServer()
        result = server.handle(
            {"id": 1, "method": "initialize", "params": {}}
        )[0]["result"]
        caps = result["capabilities"]
        self.assertEqual(caps["textDocumentSync"], 1)
        self.assertTrue(caps["hoverProvider"])
        self.assertTrue(caps["definitionProvider"])
        self.assertTrue(caps["documentSymbolProvider"])
        self.assertIn("completionProvider", caps)

    def test_diagnostics_from_checker_with_hint(self):
        _, responses = self.open_server(
            'say tool web.search("x")\n')
        diagnostics = responses[0]["params"]["diagnostics"]
        self.assertEqual(len(diagnostics), 1)
        self.assertEqual(diagnostics[0]["code"], "E_CAPABILITY")
        self.assertIn("Fix:", diagnostics[0]["message"])
        self.assertEqual(diagnostics[0]["source"], "soul")
        self.assertEqual(
            diagnostics[0]["range"]["start"]["line"], 0)

    def test_diagnostics_clear_after_fix(self):
        server, _ = self.open_server('say tool web.search("x")\n')
        responses = server.handle({
            "method": "textDocument/didChange",
            "params": {
                "textDocument": {"uri": self.URI},
                "contentChanges": [{"text": self.PROGRAM}]}})
        self.assertEqual(
            responses[0]["params"]["diagnostics"], [])

    def test_parse_error_becomes_diagnostic(self):
        _, responses = self.open_server("let x = {\n")
        diagnostics = responses[0]["params"]["diagnostics"]
        self.assertTrue(diagnostics)
        self.assertEqual(diagnostics[0]["severity"], 1)

    def test_hover_keyword_tool_and_definition(self):
        server, _ = self.open_server()
        hover = server.handle({
            "id": 2, "method": "textDocument/hover",
            "params": {"textDocument": {"uri": self.URI},
                       "position": {"line": 0, "character": 1}}}
        )[0]["result"]
        self.assertIn("Intent comes first",
                      hover["contents"]["value"])
        hover = server.handle({
            "id": 3, "method": "textDocument/hover",
            "params": {"textDocument": {"uri": self.URI},
                       "position": {"line": 1, "character": 24}}}
        )[0]["result"]
        self.assertIn("tool text.upper",
                      hover["contents"]["value"])
        hover = server.handle({
            "id": 4, "method": "textDocument/hover",
            "params": {"textDocument": {"uri": self.URI},
                       "position": {"line": 10, "character": 13}}}
        )[0]["result"]
        self.assertIn("Defined on line 8",
                      hover["contents"]["value"])

    def test_completion_keywords_tools_snippets_variables(self):
        server, _ = self.open_server()
        result = server.handle({
            "id": 5, "method": "textDocument/completion",
            "params": {"textDocument": {"uri": self.URI},
                       "position": {"line": 0, "character": 0}}}
        )[0]["result"]
        labels = {item["label"] for item in result["items"]}
        self.assertIn("step", labels)
        self.assertIn("context", labels)
        self.assertIn("web.search", labels)
        self.assertIn("text.upper", labels)
        self.assertIn("plan with steps", labels)
        self.assertIn("greet", labels)

    def test_definition_and_symbols(self):
        server, _ = self.open_server()
        definition = server.handle({
            "id": 6, "method": "textDocument/definition",
            "params": {"textDocument": {"uri": self.URI},
                       "position": {"line": 10, "character": 13}}}
        )[0]["result"]
        self.assertEqual(definition["range"]["start"]["line"], 7)
        symbols = server.handle({
            "id": 7, "method": "textDocument/documentSymbol",
            "params": {"textDocument": {"uri": self.URI}}}
        )[0]["result"]
        names = {symbol["name"] for symbol in symbols}
        self.assertIn("Search safely", names)
        self.assertIn("greet", names)
        self.assertIn("Work", names)
        self.assertIn("Search", names)
        self.assertIn("web.search", names)

    def test_stdio_framing_roundtrip(self):
        def frame(message):
            body = json.dumps(message).encode("utf-8")
            return (b"Content-Length: "
                    + str(len(body)).encode("ascii")
                    + b"\r\n\r\n" + body)

        incoming = io.BytesIO(b"".join([
            frame({"id": 1, "method": "initialize",
                   "params": {}}),
            frame({"method": "textDocument/didOpen",
                   "params": {"textDocument": {
                       "uri": self.URI,
                       "text": 'say tool web.search("x")\n'}}}),
            frame({"id": 2, "method": "shutdown", "params": {}}),
            frame({"method": "exit"}),
        ]))
        outgoing = io.BytesIO()
        exit_code = SoulLanguageServer().serve(incoming, outgoing)
        self.assertEqual(exit_code, 0)
        payload = outgoing.getvalue()
        self.assertIn(b"soul-language-server", payload)
        self.assertIn(b"E_CAPABILITY", payload)
        self.assertIn(b"publishDiagnostics", payload)

    def test_unknown_method_is_an_error_not_a_crash(self):
        server = SoulLanguageServer()
        response = server.handle(
            {"id": 9, "method": "textDocument/formatting",
             "params": {}})[0]
        self.assertEqual(response["error"]["code"], -32601)


if __name__ == "__main__":
    unittest.main()
