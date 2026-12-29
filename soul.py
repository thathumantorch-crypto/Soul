#!/usr/bin/env python3
"""
Soul v0.8 - a programming language designed for AI agents.

Soul is built around what agents actually need and general purpose
languages leave to convention:

  intent        every program states its goal up front
  capabilities  tools are denied by default and granted by name
  memory        remember / recall are language primitives
  uncertainty   beliefs carry a confidence and a source
  verification  ensure states a condition that must hold
  approval      approve blocks gate actions behind a human yes
  plan / step   named steps with retry, fallback, and step limits
  delegate      sub-agents receive a subset of the parent's grants
  schemas       tool inputs and outputs are typed and validated
  evidence      claims carry their sources through computation
  context       keep, summarise, or drop, declared before it fills
  timeouts      tools, steps, and the program carry time limits
  compiler      Soul compiles to readable Python, checker first
  language server  live diagnostics, hover, and completion in editors
  budget        a step budget stops runaway loops
  trace         every effect is recorded as a structured event
  repair        errors carry a code, a line, and a fix hint an
                agent can act on without guessing

Run:    soul run examples/hello.soul
Check:  soul check examples/hello.soul
"""

from __future__ import annotations

import argparse
import inspect
import json
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

__version__ = "0.8.0"


# ---------------------------------------------------------------- errors

class SoulError(Exception):
    """A structured error an agent can read and repair from."""

    def __init__(self, code, message, line=None, hint=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.line = line
        self.hint = hint
        self.plan = None
        self.step = None

    def to_dict(self):
        result = {
            "error": self.code,
            "message": self.message,
            "line": self.line,
            "hint": self.hint,
        }
        if self.plan:
            result["plan"] = self.plan
        if self.step:
            result["step"] = self.step
        return result

    def __str__(self):
        where = f" (line {self.line})" if self.line else ""
        text = f"{self.code}{where}: {self.message}"
        if self.hint:
            text += f"\n  hint: {self.hint}"
        return text


# ---------------------------------------------------------------- lexer

KEYWORDS = {
    "goal", "can", "cannot", "use", "budget", "steps", "let", "set",
    "say", "if", "else", "repeat", "times", "while", "fn", "return",
    "remember", "recall", "ensure", "approve", "tool", "believe",
    "confidence", "because", "true", "false", "none", "and", "or", "not",
    "plan", "step", "retry", "fallback", "within", "delegate",
    "input", "output", "evidence", "claim", "cited",
    # supported, by, at, quote, and report are contextual words,
    # so existing programs may still use them as variable names.
}

SYMBOLS = ["==", "!=", "<=", ">=", "=", "<", ">", "+", "-", "*", "/",
           "%", "(", ")", "{", "}", "[", "]", ",", ":", ".", "?"]


@dataclass
class Token:
    kind: str          # NUMBER, STRING, IDENT, KEYWORD, SYMBOL, EOF
    value: object
    line: int


def tokenize(source: str) -> list[Token]:
    tokens = []
    i, line, n = 0, 1, len(source)
    while i < n:
        ch = source[i]
        if ch == "\n":
            line += 1
            i += 1
        elif ch in " \t\r":
            i += 1
        elif ch == "#":
            while i < n and source[i] != "\n":
                i += 1
        elif ch == '"':
            start_line = line
            i += 1
            chars = []
            while i < n and source[i] != '"':
                if source[i] == "\\" and i + 1 < n:
                    esc = source[i + 1]
                    chars.append({"n": "\n", "t": "\t", '"': '"',
                                  "\\": "\\"}.get(esc, esc))
                    i += 2
                else:
                    if source[i] == "\n":
                        line += 1
                    chars.append(source[i])
                    i += 1
            if i >= n:
                raise SoulError("E_UNTERMINATED_STRING",
                                "string starting here never closes",
                                start_line,
                                'add a closing " to the string')
            i += 1
            tokens.append(Token("STRING", "".join(chars), start_line))
        elif ch.isdigit():
            start = i
            while i < n and (source[i].isdigit() or source[i] == "."):
                i += 1
            text = source[start:i]
            try:
                value = float(text) if "." in text else int(text)
            except ValueError:
                raise SoulError("E_BAD_NUMBER", f"bad number {text!r}", line)
            tokens.append(Token("NUMBER", value, line))
        elif ch.isalpha() or ch == "_":
            start = i
            while i < n and (source[i].isalnum() or source[i] == "_"):
                i += 1
            word = source[start:i]
            kind = "KEYWORD" if word in KEYWORDS else "IDENT"
            tokens.append(Token(kind, word, line))
        else:
            for sym in SYMBOLS:
                if source.startswith(sym, i):
                    tokens.append(Token("SYMBOL", sym, line))
                    i += len(sym)
                    break
            else:
                raise SoulError("E_BAD_CHARACTER",
                                f"unexpected character {ch!r}", line,
                                "remove it or check the syntax guide")
    tokens.append(Token("EOF", None, line))
    return tokens


# ---------------------------------------------------------------- parser
# AST nodes are tuples: (kind, line, ...fields)

class Parser:
    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    @property
    def current(self):
        return self.tokens[self.pos]

    def advance(self):
        tok = self.current
        self.pos += 1
        return tok

    def check(self, value):
        return self.current.value == value and self.current.kind != "EOF"

    def match(self, value):
        if self.check(value):
            self.advance()
            return True
        return False

    def expect(self, value, hint=None):
        if not self.check(value):
            raise SoulError(
                "E_SYNTAX",
                f"expected {value!r} but found {self.current.value!r}",
                self.current.line, hint)
        return self.advance()

    def expect_word(self, word, hint=None):
        if self.current.value != word:
            raise SoulError(
                "E_SYNTAX",
                f"expected {word!r} but found "
                f"{self.current.value!r}",
                self.current.line, hint)
        return self.advance()

    def expect_ident(self, what="a name"):
        if self.current.kind != "IDENT":
            raise SoulError("E_SYNTAX",
                            f"expected {what} but found "
                            f"{self.current.value!r}",
                            self.current.line)
        return self.advance()

    def parse_program(self):
        stmts = []
        while self.current.kind != "EOF":
            stmts.append(self.parse_statement())
        return stmts

    def parse_block(self):
        self.expect("{", "blocks open with { and close with }")
        stmts = []
        while not self.check("}"):
            if self.current.kind == "EOF":
                raise SoulError("E_SYNTAX", "block never closes",
                                self.current.line, "add a closing }")
            stmts.append(self.parse_statement())
        self.expect("}")
        return stmts

    def parse_dotted_name(self, allow_star=False):
        parts = [self.expect_ident("a name").value]
        while self.check("."):
            self.advance()
            if allow_star and self.check("*"):
                self.advance()
                parts.append("*")
                break
            parts.append(self.expect_ident("a name after .").value)
        return ".".join(parts)

    TYPE_NAMES = {"text", "number", "bool", "none", "any",
                  "list", "map", "belief", "evidence", "claim"}

    def parse_duration(self):
        """Parse '5 seconds', '500 milliseconds', '2 minutes'.
        Returns seconds as a float."""
        num = self.current
        if num.kind != "NUMBER" or num.value <= 0:
            raise SoulError(
                "E_SYNTAX",
                "a duration needs a count above 0", num.line,
                "write: timeout 5 seconds, timeout 500 "
                "milliseconds, or timeout 2 minutes")
        self.advance()
        unit = self.current.value
        factors = {"millisecond": 0.001, "milliseconds": 0.001,
                   "second": 1.0, "seconds": 1.0,
                   "minute": 60.0, "minutes": 60.0}
        if unit not in factors:
            raise SoulError(
                "E_SYNTAX",
                f"unknown time unit {unit!r}", num.line,
                "units are milliseconds, seconds, and minutes, "
                "as in: timeout 5 seconds")
        self.advance()
        return float(num.value) * factors[unit]

    def parse_type(self):
        tok = self.current
        if tok.value not in self.TYPE_NAMES:
            raise SoulError(
                "E_UNKNOWN_TYPE",
                f"unknown type {tok.value!r}", tok.line,
                "types are: text, number, bool, none, any, list, "
                "map, belief, evidence, claim, with list<text> "
                "style parameters and a trailing ? for optional, "
                "as in text?")
        self.advance()
        base = tok.value
        if self.match("<"):
            if base not in ("list", "map", "belief", "claim"):
                raise SoulError(
                    "E_UNKNOWN_TYPE",
                    f"type {base} takes no parameter", tok.line,
                    "only list, map, belief, and claim take a "
                    "parameter, as in list<text>")
            inner = self.parse_type()
            self.expect(">", "close the type parameter, as in "
                             "list<text>")
            result = (base, inner)
        else:
            result = (base,)
        if self.match("?"):
            result = ("optional", result)
        return result

    def parse_schema(self, tok):
        # current token is just past the tool name, at {
        self.expect("{")
        inputs, output, timeout = [], None, None
        while not self.check("}"):
            if self.current.kind == "EOF":
                raise SoulError("E_SYNTAX",
                                "tool schema never closes",
                                self.current.line, "add a closing }")
            if self.match("input"):
                while True:
                    name = self.expect_ident("an input name").value
                    self.expect(":", "write: input query: text")
                    type_ = self.parse_type()
                    default = None
                    if self.match("="):
                        default = self.parse_expr()
                    inputs.append((name, type_, default))
                    if not self.match(","):
                        break
            elif self.match("output"):
                output = self.parse_type()
            elif self.current.value == "timeout":
                self.advance()
                if timeout is not None:
                    raise SoulError(
                        "E_SYNTAX",
                        "duplicate timeout in tool schema", tok.line,
                        "declare one timeout per tool")
                timeout = self.parse_duration()
            else:
                raise SoulError(
                    "E_SYNTAX",
                    "a tool schema contains input, output, and "
                    f"timeout lines, found {self.current.value!r}",
                    self.current.line,
                    "write: tool web.search { input query: text "
                    "output list<text> timeout 5 seconds }")
        self.expect("}")
        if not inputs and output is None and timeout is None:
            raise SoulError(
                "E_SYNTAX", "tool schema is empty", tok.line,
                "declare at least an input, an output type, or "
                "a timeout")
        names = [name for name, _, _ in inputs]
        if len(set(names)) != len(names):
            raise SoulError("E_SYNTAX",
                            "duplicate input name in tool schema",
                            tok.line)
        return inputs, output, timeout

    def parse_statement(self):
        tok = self.current
        word = tok.value if tok.kind == "KEYWORD" else None

        if word == "goal":
            self.advance()
            text = self.current
            if text.kind != "STRING":
                raise SoulError("E_SYNTAX", "goal needs a quoted string",
                                tok.line, 'write: goal "what success is"')
            self.advance()
            return ("goal", tok.line, text.value)

        if word == "can":
            self.advance()
            if self.match("delegate"):
                return ("can_delegate", tok.line)
            self.expect("use", "write: can use web.search, files.read, "
                               "or: can delegate")
            names = [self.parse_dotted_name(allow_star=True)]
            while self.match(","):
                names.append(self.parse_dotted_name(allow_star=True))
            return ("can", tok.line, names)

        if word == "cannot":
            self.advance()
            if self.match("delegate"):
                return ("cannot_delegate", tok.line)
            names = [self.parse_dotted_name(allow_star=True)]
            while self.match(","):
                names.append(self.parse_dotted_name(allow_star=True))
            return ("cannot", tok.line, names)

        if word == "budget":
            self.advance()
            if self.current.value == "time":
                self.advance()
                return ("budget_time", tok.line,
                        self.parse_duration())
            self.expect("steps", "write: budget steps 10000, or "
                                 "budget time 60 seconds")
            num = self.current
            if num.kind != "NUMBER":
                raise SoulError("E_SYNTAX", "budget needs a number",
                                tok.line)
            self.advance()
            return ("budget", tok.line, int(num.value))

        if word in ("let", "set"):
            self.advance()
            name = self.expect_ident("a variable name").value
            self.expect("=", f"write: {word} {name} = value")
            return (word, tok.line, name, self.parse_expr())

        if word == "say":
            self.advance()
            return ("say", tok.line, self.parse_expr())

        if word == "remember":
            self.advance()
            if self.current.kind == "STRING":
                key = self.advance().value
            else:
                key = self.expect_ident("a memory key").value
            self.expect("=", "write: remember topic = value")
            return ("remember", tok.line, key, self.parse_expr())

        if word == "if":
            self.advance()
            cond = self.parse_expr()
            then = self.parse_block()
            otherwise = []
            if self.match("else"):
                otherwise = self.parse_block()
            return ("if", tok.line, cond, then, otherwise)

        if word == "repeat":
            self.advance()
            count = self.parse_expr()
            self.expect("times", "write: repeat 3 times { ... }")
            return ("repeat", tok.line, count, self.parse_block())

        if word == "while":
            self.advance()
            cond = self.parse_expr()
            return ("while", tok.line, cond, self.parse_block())

        if word == "fn":
            self.advance()
            name = self.expect_ident("a function name").value
            self.expect("(")
            params = []
            if not self.check(")"):
                params.append(self.expect_ident("a parameter").value)
                while self.match(","):
                    params.append(self.expect_ident("a parameter").value)
            self.expect(")")
            return ("fn", tok.line, name, params, self.parse_block())

        if word == "return":
            self.advance()
            if self.check("}") or self.current.kind == "EOF":
                return ("return", tok.line, ("none", tok.line))
            return ("return", tok.line, self.parse_expr())

        if word == "ensure":
            self.advance()
            cond = self.parse_expr()
            message = None
            if self.match("else"):
                msg = self.current
                if msg.kind != "STRING":
                    raise SoulError("E_SYNTAX",
                                    "ensure else needs a quoted message",
                                    tok.line)
                self.advance()
                message = msg.value
            return ("ensure", tok.line, cond, message)

        if word == "approve":
            self.advance()
            desc = self.current
            if desc.kind != "STRING":
                raise SoulError("E_SYNTAX",
                                "approve needs a quoted description",
                                tok.line,
                                'write: approve "Send the email" { ... }')
            self.advance()
            return ("approve", tok.line, desc.value, self.parse_block())

        if word == "plan":
            self.advance()
            name = self.current
            if name.kind != "STRING":
                raise SoulError("E_SYNTAX",
                                "plan needs a quoted name", tok.line,
                                'write: plan "Publish the update" { ... }')
            self.advance()
            return ("plan", tok.line, name.value, self.parse_block())

        if word == "step":
            self.advance()
            name = self.current
            if name.kind != "STRING":
                raise SoulError("E_SYNTAX",
                                "step needs a quoted name", tok.line,
                                'write: step "Gather findings" { ... }')
            self.advance()
            retry, within, timeout = 0, None, None
            while True:
                if self.current.value == "timeout":
                    self.advance()
                    timeout = self.parse_duration()
                elif self.match("retry"):
                    num = self.current
                    if num.kind != "NUMBER" or num.value < 0:
                        raise SoulError(
                            "E_SYNTAX",
                            "retry needs a count of 0 or more", tok.line,
                            'write: step "Fetch" retry 2 { ... }')
                    self.advance()
                    retry = int(num.value)
                elif self.match("within"):
                    num = self.current
                    if num.kind != "NUMBER" or num.value <= 0:
                        raise SoulError(
                            "E_SYNTAX",
                            "within needs a step count above 0", tok.line,
                            'write: step "Fetch" within 500 steps { ... }')
                    self.advance()
                    within = int(num.value)
                    self.expect("steps",
                                'write: step "Fetch" within 500 steps '
                                "{ ... }")
                else:
                    break
            body = self.parse_block()
            fallback = []
            if self.match("fallback"):
                fallback = self.parse_block()
            return ("step", tok.line, name.value, retry, within,
                    body, fallback, timeout)

        if tok.kind == "IDENT" and tok.value == "context" and (
                self.tokens[self.pos + 1].value in ("{", "limit")):
            self.advance()
            limit = None
            if self.current.value == "limit":
                self.advance()
                num = self.current
                if num.kind != "NUMBER" or num.value <= 0:
                    raise SoulError(
                        "E_SYNTAX",
                        "context limit needs a token count above 0",
                        tok.line,
                        "write: context limit 4000 tokens { ... }")
                self.advance()
                limit = int(num.value)
                self.expect_word("tokens",
                                 "write: context limit 4000 tokens "
                                 "{ ... }")
            self.expect("{", "write: context { keep decisions "
                             "summarise findings drop raw }")
            policies = {}
            while not self.check("}"):
                if self.current.kind == "EOF":
                    raise SoulError("E_SYNTAX",
                                    "context block never closes",
                                    self.current.line,
                                    "add a closing }")
                policy = self.current.value
                if policy == "summarize":
                    policy = "summarise"
                if policy not in ("keep", "summarise", "drop"):
                    raise SoulError(
                        "E_SYNTAX",
                        "a context block contains keep, summarise, "
                        f"and drop lines, found {policy!r}",
                        self.current.line,
                        "write: context { keep decisions "
                        "summarise findings drop raw }")
                self.advance()
                while True:
                    category = self.expect_ident(
                        "a context category").value
                    if (category in policies
                            and policies[category] != policy):
                        raise SoulError(
                            "E_CONTEXT_POLICY",
                            f"category {category!r} is declared "
                            f"both {policies[category]} and {policy}",
                            tok.line,
                            "give each category one policy")
                    policies[category] = policy
                    if not self.match(","):
                        break
            self.expect("}")
            return ("context_decl", tok.line, limit, policies)

        if (tok.kind == "IDENT" and tok.value == "note"
                and self.tokens[self.pos + 1].kind == "IDENT"):
            self.advance()
            category = self.advance().value
            return ("note", tok.line, category, self.parse_expr())

        if (tok.kind == "IDENT" and tok.value == "compact"
                and self.tokens[self.pos + 1].value == "context"):
            self.advance()
            self.advance()
            return ("compact", tok.line)

        if (tok.kind == "IDENT" and tok.value == "report"
                and self.tokens[self.pos + 1].value != "("):
            self.advance()
            items = [self.parse_expr()]
            while self.match(","):
                items.append(self.parse_expr())
            return ("report", tok.line, items)

        if word == "tool":
            # tool name { ... } declares a schema; tool name(args)
            # is a call. Look ahead, and rewind if it is a call.
            saved = self.pos
            self.advance()
            try:
                name = self.parse_dotted_name()
            except SoulError:
                self.pos = saved
                return ("expr", tok.line, self.parse_expr())
            if self.check("{"):
                inputs, output, timeout = self.parse_schema(tok)
                return ("schema", tok.line, name, inputs, output,
                        timeout)
            self.pos = saved
            return ("expr", tok.line, self.parse_expr())

        # expression statement (function call, tool call, ...)
        return ("expr", tok.line, self.parse_expr())

    # expressions, lowest precedence first
    def parse_expr(self):
        return self.parse_or()

    def parse_or(self):
        node = self.parse_and()
        while self.check("or"):
            tok = self.advance()
            node = ("binop", tok.line, "or", node, self.parse_and())
        return node

    def parse_and(self):
        node = self.parse_equality()
        while self.check("and"):
            tok = self.advance()
            node = ("binop", tok.line, "and", node, self.parse_equality())
        return node

    def parse_equality(self):
        node = self.parse_comparison()
        while self.current.value in ("==", "!="):
            tok = self.advance()
            node = ("binop", tok.line, tok.value, node,
                    self.parse_comparison())
        return node

    def parse_comparison(self):
        node = self.parse_term()
        while self.current.value in ("<", ">", "<=", ">="):
            tok = self.advance()
            node = ("binop", tok.line, tok.value, node, self.parse_term())
        return node

    def parse_term(self):
        node = self.parse_factor()
        while self.current.value in ("+", "-"):
            tok = self.advance()
            node = ("binop", tok.line, tok.value, node, self.parse_factor())
        return node

    def parse_factor(self):
        node = self.parse_unary()
        while self.current.value in ("*", "/", "%"):
            tok = self.advance()
            node = ("binop", tok.line, tok.value, node, self.parse_unary())
        return node

    def parse_unary(self):
        tok = self.current
        if tok.value == "not":
            self.advance()
            return ("not", tok.line, self.parse_unary())
        if tok.value == "-":
            self.advance()
            return ("neg", tok.line, self.parse_unary())
        return self.parse_postfix()

    def parse_postfix(self):
        node = self.parse_primary()
        while True:
            tok = self.current
            if tok.value == "[":
                self.advance()
                index = self.parse_expr()
                self.expect("]")
                node = ("index", tok.line, node, index)
            elif tok.value == "." and node[0] in ("var", "index", "member",
                                                  "call", "tool"):
                self.advance()
                if self.current.kind not in ("IDENT", "KEYWORD"):
                    raise SoulError("E_SYNTAX",
                                    "expected a field name but found "
                                    f"{self.current.value!r}",
                                    self.current.line)
                name = self.advance().value
                node = ("member", tok.line, node, name)
            else:
                return node

    def parse_call_args(self):
        self.expect("(")
        args, kwargs = [], {}
        if not self.check(")"):
            while True:
                if (self.current.kind == "IDENT"
                        and self.tokens[self.pos + 1].value == "="):
                    key = self.advance().value
                    self.advance()
                    kwargs[key] = self.parse_expr()
                else:
                    args.append(self.parse_expr())
                if not self.match(","):
                    break
        self.expect(")")
        return args, kwargs

    def parse_primary(self):
        tok = self.current

        if tok.kind == "NUMBER":
            self.advance()
            return ("number", tok.line, tok.value)
        if tok.kind == "STRING":
            self.advance()
            return ("string", tok.line, tok.value)
        if tok.value == "true":
            self.advance()
            return ("bool", tok.line, True)
        if tok.value == "false":
            self.advance()
            return ("bool", tok.line, False)
        if tok.value == "none":
            self.advance()
            return ("none", tok.line)
        if tok.value == "recall":
            self.advance()
            if self.current.kind == "STRING":
                key = self.advance().value
            else:
                key = self.expect_ident("a memory key").value
            return ("recall", tok.line, key)
        if tok.value == "believe":
            self.advance()
            value = self.parse_expr()
            self.expect("confidence",
                        "write: believe value confidence 0.8 "
                        'because "source"')
            conf = self.current
            if conf.kind != "NUMBER":
                raise SoulError("E_SYNTAX",
                                "confidence needs a number from 0 to 1",
                                tok.line)
            self.advance()
            self.expect("because", "a belief must name its source")
            source = self.current
            if source.kind != "STRING":
                raise SoulError("E_SYNTAX",
                                "because needs a quoted source", tok.line)
            self.advance()
            return ("believe", tok.line, value, float(conf.value),
                    source.value)
        if (tok.kind == "IDENT" and tok.value == "context"
                and self.tokens[self.pos + 1].value
                in ("brief", "tokens", "entries")):
            self.advance()
            what = self.advance().value
            return ("context_value", tok.line, what)
        if tok.value == "evidence":
            self.advance()
            title = self.parse_expr()
            self.expect_word("at",
                             'write: evidence "Title" at "locator" '
                             'quote "exact words"')
            locator = self.parse_expr()
            quote = None
            if self.current.value == "quote":
                self.advance()
                quote = self.parse_expr()
            return ("evidence", tok.line, title, locator, quote)
        if tok.value == "claim":
            self.advance()
            value = self.parse_expr()
            self.expect_word("supported",
                             'write: claim "value" supported by '
                             "source confidence 0.9")
            self.expect_word("by",
                             'write: claim "value" supported by '
                             "source")
            sources = [self.parse_expr()]
            while self.match(","):
                sources.append(self.parse_expr())
            confidence = None
            if self.match("confidence"):
                num = self.current
                if num.kind != "NUMBER":
                    raise SoulError(
                        "E_SYNTAX",
                        "confidence needs a number from 0 to 1",
                        tok.line)
                self.advance()
                confidence = float(num.value)
            return ("claim", tok.line, value, sources, confidence)
        if tok.value == "cited":
            self.advance()
            return ("cited", tok.line, self.parse_postfix())
        if tok.value == "delegate":
            self.advance()
            task = self.current
            if task.kind != "STRING":
                raise SoulError(
                    "E_SYNTAX", "delegate needs a quoted task", tok.line,
                    'write: delegate "Research pricing" '
                    "can use web.search budget steps 5000")
            self.advance()
            caps, budget, timeout = [], None, None
            while True:
                if self.current.value == "timeout":
                    self.advance()
                    timeout = self.parse_duration()
                elif self.check("can"):
                    self.advance()
                    self.expect("use", "write: delegate \"task\" "
                                       "can use web.search")
                    caps = [self.parse_dotted_name(allow_star=True)]
                    while self.match(","):
                        caps.append(
                            self.parse_dotted_name(allow_star=True))
                elif self.check("budget"):
                    self.advance()
                    self.expect("steps", "write: delegate \"task\" "
                                         "budget steps 5000")
                    num = self.current
                    if num.kind != "NUMBER" or num.value <= 0:
                        raise SoulError(
                            "E_SYNTAX",
                            "delegate budget needs a count above 0",
                            tok.line)
                    self.advance()
                    budget = int(num.value)
                else:
                    break
            return ("delegate", tok.line, task.value, caps, budget,
                    timeout)
        if tok.value == "tool":
            self.advance()
            name = self.parse_dotted_name()
            args, kwargs = self.parse_call_args()
            return ("tool", tok.line, name, args, kwargs)
        if tok.kind == "IDENT":
            self.advance()
            if self.check("("):
                args, kwargs = self.parse_call_args()
                return ("call", tok.line, tok.value, args, kwargs)
            return ("var", tok.line, tok.value)
        if tok.value == "(":
            self.advance()
            node = self.parse_expr()
            self.expect(")")
            return node
        if tok.value == "[":
            self.advance()
            items = []
            if not self.check("]"):
                items.append(self.parse_expr())
                while self.match(","):
                    items.append(self.parse_expr())
            self.expect("]")
            return ("list", tok.line, items)
        if tok.value == "{":
            self.advance()
            pairs = []
            if not self.check("}"):
                while True:
                    if self.current.kind == "STRING":
                        key = self.advance().value
                    else:
                        key = self.expect_ident("a key").value
                    self.expect(":")
                    pairs.append((key, self.parse_expr()))
                    if not self.match(","):
                        break
            self.expect("}")
            return ("map", tok.line, pairs)

        raise SoulError("E_SYNTAX",
                        f"unexpected {tok.value!r}", tok.line,
                        "check the syntax guide in SPEC.md")


def parse(source: str):
    return Parser(tokenize(source)).parse_program()


# ---------------------------------------------------------------- values

@dataclass
class Belief:
    value: object
    confidence: float
    source: str

    def __str__(self):
        return (f"{display(self.value)} "
                f"(confidence {self.confidence:.2f}, "
                f"source: {self.source})")


@dataclass
class Evidence:
    """One source behind a claim: what it is, where it lives, and
    optionally the exact words relied on."""
    title: str
    locator: str = None
    quote: str = None

    def key(self):
        return (self.title, self.locator, self.quote)

    def __str__(self):
        text = self.title
        if self.locator:
            text += f" <{self.locator}>"
        if self.quote:
            text += f' "{self.quote}"'
        return text


@dataclass
class Claim:
    """A value with its provenance attached. Citations travel with
    the value through computation instead of being reconstructed
    at the end from memory."""
    value: object
    evidence: list = field(default_factory=list)
    confidence: float = None

    @property
    def cited(self):
        return len(self.evidence) > 0

    def __str__(self):
        parts = []
        if self.confidence is not None:
            parts.append(f"confidence {self.confidence:.2f}")
        if self.evidence:
            noun = "source" if len(self.evidence) == 1 else "sources"
            parts.append(f"{len(self.evidence)} {noun}")
        else:
            parts.append("uncited")
        return f"{display(self.value)} ({', '.join(parts)})"


@dataclass
class ContextEntry:
    category: str
    text: str
    policy: str = "summarise"   # keep, summarise, or drop
    summary: bool = False


def merge_evidence(*groups):
    merged, seen = [], set()
    for group in groups:
        for item in group:
            if item.key() not in seen:
                seen.add(item.key())
                merged.append(item)
    return merged


def provenance_of(value):
    """(evidence list, confidence or None) carried by a value."""
    if isinstance(value, Claim):
        return list(value.evidence), value.confidence
    if isinstance(value, Belief):
        # A belief contributes its confidence to derived values.
        # Its source becomes evidence only when a claim is made
        # from it explicitly.
        return [], value.confidence
    return [], None


def unwrap(value):
    if isinstance(value, (Claim, Belief)):
        return value.value
    return value


@dataclass
class SoulFunction:
    name: str
    params: list
    body: list
    env: "Env"
    compiled: object = None


@dataclass
class DefaultThunk:
    """A schema default compiled to a Python callable taking env,
    so it evaluates at call time like the interpreter's AST."""
    fn: object


def display(value) -> str:
    if value is None:
        return "none"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (Belief, Evidence, Claim)):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(display(v) for v in value) + "]"
    if isinstance(value, dict):
        inner = ", ".join(f"{k}: {display(v)}" for k, v in value.items())
        return "{" + inner + "}"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def truthy(value) -> bool:
    if isinstance(value, (Belief, Claim)):
        return truthy(value.value)
    return bool(value)


class ReturnSignal(Exception):
    def __init__(self, value):
        self.value = value


class Env:
    def __init__(self, parent=None):
        self.vars = {}
        self.parent = parent

    def get(self, name, line):
        env = self
        while env is not None:
            if name in env.vars:
                return env.vars[name]
            env = env.parent
        raise SoulError("E_UNDEFINED", f"{name!r} is not defined", line,
                        f"define it first with: let {name} = value")

    def set_existing(self, name, value, line):
        env = self
        while env is not None:
            if name in env.vars:
                env.vars[name] = value
                return
            env = env.parent
        raise SoulError("E_UNDEFINED", f"{name!r} is not defined", line,
                        f"use let {name} = value the first time")


# ---------------------------------------------------------------- runtime

def builtin_tools():
    return {
        "text.upper": lambda text: text.upper(),
        "text.lower": lambda text: text.lower(),
        "text.length": lambda text: len(text),
        "text.contains": lambda text, part: part in text,
        "list.length": lambda items: len(items),
        "list.join": lambda items, sep=", ": sep.join(
            display(x) for x in items),
        "time.today": lambda: date.today().isoformat(),
        "json.encode": lambda value: json.dumps(_plain(value)),
        "json.decode": lambda text: json.loads(text),
    }


# ---------------------------------------------------------------- schemas
# A type is a tuple: ("text",), ("list", inner), ("optional", inner).
# A schema input is (name, type, default) where default is an AST
# node from a Soul declaration, a plain value from the host, or the
# NO_DEFAULT sentinel when the input is required.

class _NoDefault:
    pass


NO_DEFAULT = _NoDefault()


@dataclass
class ToolSchema:
    inputs: list = field(default_factory=list)   # [(name, type, default)]
    output: tuple = None                         # type tuple or None
    timeout: float = None                        # seconds or None

    def describe_inputs(self):
        parts = []
        for name, type_, default in self.inputs:
            text = f"{name}: {format_type(type_)}"
            if default is not NO_DEFAULT:
                text += " (optional)"
            parts.append(text)
        return ", ".join(parts) or "no inputs"


def format_type(type_):
    if type_ is None:
        return "any"
    base = type_[0]
    if base == "optional":
        return format_type(type_[1]) + "?"
    if len(type_) > 1:
        return f"{base}<{format_type(type_[1])}>"
    return base


def type_name(value):
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "text"
    if isinstance(value, Belief):
        return f"belief<{type_name(value.value)}>"
    if isinstance(value, Evidence):
        return "evidence"
    if isinstance(value, Claim):
        return f"claim<{type_name(value.value)}>"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "map"
    return type(value).__name__


def matches_type(value, type_):
    if type_ is None:
        return True
    base = type_[0]
    if base == "any":
        return True
    if base == "optional":
        return value is None or matches_type(value, type_[1])
    if base == "none":
        return value is None
    if base == "bool":
        return isinstance(value, bool)
    if base == "number":
        return (isinstance(value, (int, float))
                and not isinstance(value, bool))
    if base == "text":
        return isinstance(value, str)
    if base == "list":
        if not isinstance(value, list):
            return False
        return (len(type_) == 1
                or all(matches_type(v, type_[1]) for v in value))
    if base == "map":
        if not isinstance(value, dict):
            return False
        return (len(type_) == 1
                or all(matches_type(v, type_[1])
                       for v in value.values()))
    if base == "belief":
        if not isinstance(value, Belief):
            return False
        return (len(type_) == 1
                or matches_type(value.value, type_[1]))
    if base == "evidence":
        return isinstance(value, Evidence)
    if base == "claim":
        if not isinstance(value, Claim):
            return False
        return (len(type_) == 1
                or matches_type(value.value, type_[1]))
    return False


def parse_type_string(text):
    """Parse a host supplied type such as 'list<text>' or 'text?'."""
    tokens = tokenize(text)
    parser = Parser(tokens)
    result = parser.parse_type()
    if parser.current.kind != "EOF":
        raise SoulError("E_UNKNOWN_TYPE",
                        f"bad type {text!r}", None,
                        "types are: text, number, bool, none, any, "
                        "list, map, belief, list<text>, text?")
    return result


def schema_from_host(spec):
    """Accept {'input': {'query': 'text'}, 'output': 'list<text>'}
    or a ToolSchema, and return a ToolSchema."""
    if isinstance(spec, ToolSchema):
        return spec
    inputs = []
    for name, type_text in (spec.get("input") or {}).items():
        inputs.append((name, parse_type_string(type_text), NO_DEFAULT))
    output = (parse_type_string(spec["output"])
              if spec.get("output") else None)
    timeout = spec.get("timeout", spec.get("timeout_seconds"))
    return ToolSchema(inputs=inputs, output=output,
                      timeout=float(timeout)
                      if timeout is not None else None)


def builtin_schemas():
    def schema(inputs, output):
        return ToolSchema(
            inputs=[(name, parse_type_string(t), NO_DEFAULT)
                    for name, t in inputs],
            output=parse_type_string(output))
    return {
        "text.upper": schema([("text", "text")], "text"),
        "text.lower": schema([("text", "text")], "text"),
        "text.length": schema([("text", "text")], "number"),
        "text.contains": schema([("text", "text"),
                                 ("part", "text")], "bool"),
        "list.length": schema([("items", "list")], "number"),
        "list.join": ToolSchema(
            inputs=[("items", ("list",), NO_DEFAULT),
                    ("sep", ("text",), ", ")],
            output=("text",)),
        "time.today": schema([], "text"),
        "json.encode": schema([("value", "any")], "text"),
        "json.decode": schema([("text", "text")], "any"),
    }


def schemas_equal(left, right):
    if left.output != right.output:
        return False
    if left.timeout != right.timeout:
        return False
    if len(left.inputs) != len(right.inputs):
        return False
    for (lname, ltype, ldefault), (rname, rtype, rdefault) in zip(
            left.inputs, right.inputs):
        if lname != rname or ltype != rtype:
            return False
        # Defaults compare by presence only. A program may restate
        # a host default, and the host default wins at call time.
        if (ldefault is NO_DEFAULT) != (rdefault is NO_DEFAULT):
            return False
    return True


def _plain(value):
    if isinstance(value, Evidence):
        return {"__soul": "evidence", "title": value.title,
                "locator": value.locator, "quote": value.quote}
    if isinstance(value, Claim):
        return {"__soul": "claim", "value": _plain(value.value),
                "confidence": value.confidence,
                "evidence": [_plain(item) for item in value.evidence]}
    if isinstance(value, Belief):
        return {"value": _plain(value.value),
                "confidence": value.confidence, "source": value.source}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


def revive_value(value):
    """Turn plain data (for example memory loaded from JSON) back
    into Soul values, so a remembered claim keeps its citations."""
    if isinstance(value, list):
        return [revive_value(v) for v in value]
    if isinstance(value, dict):
        kind = value.get("__soul")
        if kind == "evidence":
            return Evidence(title=value.get("title"),
                            locator=value.get("locator"),
                            quote=value.get("quote"))
        if kind == "claim":
            return Claim(
                value=revive_value(value.get("value")),
                evidence=[revive_value(item)
                          for item in value.get("evidence", [])],
                confidence=value.get("confidence"))
        return {k: revive_value(v) for k, v in value.items()}
    return value


@dataclass
class SoulRuntime:
    tools: dict = field(default_factory=dict)
    memory: dict = field(default_factory=dict)
    approve: object = None          # callable(description) -> bool
    output: object = None           # callable(text) ; default print
    # callable(task, capabilities, budget, context) -> result
    delegate: object = None
    schemas: dict = field(default_factory=dict)
    # callable(category, texts, target_tokens) -> summary text
    summarizer: object = None
    # callable(text) -> token count; default is a chars/4 estimate
    token_counter: object = None
    context_limit: int = None
    context_policies: dict = field(default_factory=dict)
    context_entries: list = field(default_factory=list)
    goal: str = None
    capabilities: set = field(default_factory=set)
    denied: set = field(default_factory=set)
    can_delegate: bool = False
    delegate_depth: int = 0
    max_delegate_depth: int = 3
    budget: int = 100000
    steps: int = 0
    step_limits: list = field(default_factory=list)
    time_budget: float = None
    deadline: float = None
    time_limits: list = field(default_factory=list)
    trace: list = field(default_factory=list)

    def __post_init__(self):
        merged = builtin_tools()
        merged.update(self.tools)
        self.tools = merged
        merged_schemas = builtin_schemas()
        for name, spec in self.schemas.items():
            merged_schemas[name] = schema_from_host(spec)
        self.schemas = merged_schemas
        if self.output is None:
            self.output = print
        if self.approve is None:
            self.approve = self._ask_human

    @staticmethod
    def _ask_human(description):
        if not sys.stdin.isatty():
            return False
        answer = input(f"Approve: {description}? [y/N] ").strip().lower()
        return answer in ("y", "yes")

    def emit(self, event, **fields):
        self.trace.append({"event": event, **fields})

    def tick(self, line):
        self.steps += 1
        if self.steps > self.budget:
            raise SoulError(
                "E_BUDGET_EXCEEDED",
                f"step budget of {self.budget} exceeded", line,
                "raise it with: budget steps N, or fix the loop")
        for name, deadline, limit in self.step_limits:
            if self.steps > deadline:
                raise SoulError(
                    "E_STEP_BUDGET_EXCEEDED",
                    f"step {name!r} exceeded its limit of "
                    f"{limit} steps", line,
                    "raise the within limit, or split the step "
                    "into smaller steps")
        now = time.monotonic()
        if self.deadline is not None and now > self.deadline:
            raise SoulError(
                "E_TIME_BUDGET_EXCEEDED",
                f"program time budget of {self.time_budget:g} "
                "seconds exceeded", line,
                "raise it with: budget time N seconds, or make "
                "the work faster")
        for name, deadline, seconds in self.time_limits:
            if now > deadline:
                raise SoulError(
                    "E_STEP_TIMEOUT",
                    f"step {name!r} exceeded its timeout of "
                    f"{seconds:g} seconds", line,
                    "raise the step timeout, retry, or add a "
                    "fallback")

    def allowed(self, tool_name):
        for pattern in self.denied:
            if pattern == tool_name or (
                    pattern.endswith(".*")
                    and tool_name.startswith(pattern[:-1])):
                return False
        for pattern in self.capabilities:
            if pattern == tool_name or (
                    pattern.endswith(".*")
                    and tool_name.startswith(pattern[:-1])):
                return True
        return False

    def effective_deadline(self, own_timeout=None,
                           own_code="E_TOOL_TIMEOUT",
                           own_label="tool"):
        """The nearest deadline among a call's own timeout, any
        enclosing step timeout, and the program time budget.
        Returns (seconds remaining or None, error code, label)."""
        now = time.monotonic()
        candidates = []
        if own_timeout is not None:
            candidates.append((own_timeout, own_code, own_label))
        for name, deadline, seconds in self.time_limits:
            candidates.append((deadline - now, "E_STEP_TIMEOUT",
                               f"step {name!r}"))
        if self.deadline is not None:
            candidates.append((self.deadline - now,
                               "E_TIME_BUDGET_EXCEEDED",
                               "program time budget"))
        if not candidates:
            return None, None, None
        return min(candidates, key=lambda item: item[0])

    def call_host(self, fn, args, kwargs, timeout):
        """Call host code, waiting at most timeout seconds.

        A timeout means Soul stops waiting. Python cannot kill a
        running thread, so the host work may still finish in the
        background. Hosts that accept a `cancel` argument receive
        a threading.Event that is set on timeout, so cooperative
        tools can stop themselves. Hosts needing hard cancellation
        should run tools in a separate process."""
        if timeout is None:
            return fn(*args, **kwargs)
        cancel = threading.Event()
        call_kwargs = dict(kwargs)
        try:
            params = inspect.signature(fn).parameters
            accepts_cancel = (
                "cancel" in params
                or any(p.kind == inspect.Parameter.VAR_KEYWORD
                       for p in params.values()))
        except (TypeError, ValueError):
            accepts_cancel = False
        if accepts_cancel and "cancel" not in call_kwargs:
            call_kwargs["cancel"] = cancel
        outcome = {}

        def target():
            try:
                outcome["result"] = fn(*args, **call_kwargs)
            except BaseException as exc:    # noqa: BLE001
                outcome["error"] = exc

        worker = threading.Thread(target=target, daemon=True)
        worker.start()
        worker.join(max(0.0, timeout))
        if worker.is_alive():
            cancel.set()
            raise TimeoutError(timeout)
        if "error" in outcome:
            raise outcome["error"]
        return outcome.get("result")

    def run(self, source: str):
        program = parse(source)
        env = Env()
        try:
            self.exec_block(program, env)
        except ReturnSignal:
            pass
        return self

    # -- shared primitives: interpreter and compiled code both
    #    call these, so semantics cannot drift between them.

    def declare_goal(self, text):
        self.goal = text
        self.emit("goal", text=text)

    def grant(self, names):
        self.capabilities.update(names)
        self.emit("capabilities_granted", names=list(names))

    def deny(self, names):
        self.denied.update(names)
        self.emit("capabilities_denied", names=list(names))

    def grant_delegate(self):
        self.can_delegate = True
        self.emit("delegate_granted")

    def deny_delegate(self):
        self.can_delegate = False
        self.denied.add("delegate")
        self.emit("delegate_denied")

    def set_budget(self, steps):
        self.budget = steps
        self.emit("budget", steps=steps)

    def set_time_budget(self, seconds):
        self.time_budget = seconds
        self.deadline = time.monotonic() + seconds
        self.emit("time_budget", seconds=seconds)

    def declare_schema(self, name, inputs, output, timeout, line):
        declared = ToolSchema(inputs=list(inputs), output=output,
                              timeout=timeout)
        existing = self.schemas.get(name)
        if existing is not None and not schemas_equal(existing,
                                                      declared):
            raise SoulError(
                "E_SCHEMA_MISMATCH",
                f"declared schema for {name!r} does not match "
                "the host contract", line,
                f"the host expects input "
                f"{existing.describe_inputs()} and output "
                f"{format_type(existing.output)}; align the "
                "declaration with it")
        if existing is None:
            self.schemas[name] = declared
        self.emit("schema_declared", tool=name,
                  inputs=declared.describe_inputs(),
                  output=format_type(declared.output),
                  timeout=declared.timeout)

    def say_value(self, value):
        text = display(value)
        self.emit("say", text=text)
        self.output(text)

    def remember_value(self, key, value):
        self.memory[key] = value
        self.emit("memory_write", key=key, value=display(value))

    def recall_value(self, key):
        value = self.memory.get(key)
        self.emit("memory_read", key=key, found=key in self.memory)
        return value

    def ensure_value(self, condition, message, line):
        if not truthy(condition):
            message = message or "a required condition did not hold"
            self.emit("ensure_failed", message=message, line=line)
            raise SoulError(
                "E_ENSURE_FAILED", message, line,
                "the program checked its own work and stopped; "
                "fix the cause, do not remove the check")
        self.emit("ensure_passed", line=line)

    def approve_gate(self, description):
        # Waiting on a human is not agent work. Deadlines pause
        # while approval is pending.
        wait_started = time.monotonic()
        granted = bool(self.approve(description))
        waited = time.monotonic() - wait_started
        if self.deadline is not None:
            self.deadline += waited
        self.time_limits = [
            (name, deadline + waited, seconds)
            for name, deadline, seconds in self.time_limits]
        self.emit("approval_granted" if granted
                  else "approval_denied", description=description)
        if not granted:
            self.output(f"Not approved, skipped: {description}")
        return granted

    def declare_context(self, limit, policies, line):
        if limit is not None:
            self.context_limit = limit
        for category, policy in policies.items():
            existing = self.context_policies.get(category)
            if existing is not None and existing != policy:
                raise SoulError(
                    "E_CONTEXT_POLICY",
                    f"category {category!r} is declared both "
                    f"{existing} and {policy}", line,
                    "give each category one policy")
            self.context_policies[category] = policy
        for entry in self.context_entries:
            if entry.category in policies:
                entry.policy = policies[entry.category]
        self.emit("context_declared", limit=self.context_limit,
                  policies=dict(self.context_policies))
        self.compact_context(line)

    def note_context(self, category, value, line):
        if isinstance(value, Claim):
            text = display(value.value)
            for item in value.evidence:
                text += f" [source: {item}]"
            if not value.evidence:
                text += " [uncited]"
        else:
            text = display(value)
        policy = self.context_policies.get(category, "summarise")
        self.context_entries.append(
            ContextEntry(category=category, text=text,
                         policy=policy))
        self.emit("context_note", category=category, policy=policy,
                  tokens=self.count_tokens(text),
                  total=self.context_tokens(),
                  limit=self.context_limit)
        self.compact_context(line)

    def report_values(self, items):
        values = []
        for value in items:
            if isinstance(value, list):
                values.extend(value)
            else:
                values.append(value)
        for text_line in self.render_report(values):
            self.output(text_line)

    def repeat_count(self, count, line):
        if not isinstance(count, (int, float)) or count < 0:
            raise SoulError("E_TYPE", "repeat needs a count of 0 "
                            "or more", line)
        return int(count)

    def make_function(self, name, params, compiled, env):
        return SoulFunction(name, list(params), [], env,
                            compiled=compiled)

    def call_function(self, fn, name, args, kwargs, line):
        if not isinstance(fn, SoulFunction):
            raise SoulError("E_NOT_CALLABLE",
                            f"{name!r} is not a function", line,
                            "tools are called as: tool name(args)")
        if kwargs:
            raise SoulError("E_SYNTAX",
                            "named arguments are for tool calls",
                            line)
        if len(args) != len(fn.params):
            raise SoulError(
                "E_ARITY",
                f"{fn.name} takes {len(fn.params)} argument(s), "
                f"got {len(args)}", line)
        call_env = Env(fn.env)
        call_env.vars.update(zip(fn.params, args))
        try:
            if fn.compiled is not None:
                fn.compiled(call_env)
            else:
                self.exec_block(fn.body, call_env)
        except ReturnSignal as signal:
            return signal.value
        return None

    def make_belief(self, value, confidence, source, line):
        if not 0.0 <= confidence <= 1.0:
            raise SoulError("E_CONFIDENCE_RANGE",
                            "confidence must be between 0 and 1",
                            line)
        belief = Belief(value, confidence, source)
        self.emit("belief", value=display(belief.value),
                  confidence=confidence, source=source)
        return belief

    def neg_value(self, value):
        if isinstance(value, Claim):
            return Claim(-value.value, list(value.evidence),
                         value.confidence)
        return -unwrap(value)

    def index_value(self, target, index_raw, line):
        index = unwrap(index_raw)
        try:
            result = unwrap(target)[index]
        except (KeyError, IndexError, TypeError):
            raise SoulError("E_INDEX",
                            f"no {display(index)!r} in "
                            f"{display(target)}", line,
                            "check the key or position exists first")
        if isinstance(target, Claim):
            return Claim(result, list(target.evidence),
                         target.confidence)
        return result

    def member_value(self, target, name, line):
        if isinstance(target, Belief) and name in (
                "value", "confidence", "source"):
            return getattr(target, name)
        if isinstance(target, Evidence) and name in (
                "title", "locator", "quote"):
            return getattr(target, name)
        if isinstance(target, Claim) and name in (
                "value", "confidence", "evidence", "cited"):
            return getattr(target, name)
        inner = unwrap(target)
        if isinstance(inner, dict) and name in inner:
            result = inner[name]
            if isinstance(target, Claim):
                return Claim(result, list(target.evidence),
                             target.confidence)
            return result
        if isinstance(inner, (list, str)) and name == "length":
            return len(inner)
        raise SoulError("E_NO_FIELD",
                        f"{display(target)} has no field {name!r}",
                        line)

    def context_value_of(self, what):
        if what == "brief":
            return self.context_brief()
        if what == "tokens":
            return self.context_tokens()
        return len(self.context_entries)

    def make_evidence(self, title, locator, quote, line):
        for label, part in (("title", title),
                            ("locator", locator),
                            ("quote", quote)):
            if part is not None and (
                    not isinstance(part, str) or not part.strip()):
                raise SoulError(
                    "E_EVIDENCE_TYPE",
                    f"evidence {label} must be non-empty text, "
                    f"got {type_name(part)}", line,
                    'write: evidence "Title" at "locator" '
                    'quote "exact words"')
        item = Evidence(title=title, locator=locator, quote=quote)
        self.emit("evidence_created", title=title,
                  locator=locator, quoted=quote is not None)
        return item

    def make_claim(self, raw, source_values, confidence, line):
        inherited, inherited_confidence = provenance_of(raw)
        if isinstance(raw, Belief):
            inherited = [Evidence(title=raw.source)]
        sources = []
        for source in source_values:
            if isinstance(source, Evidence):
                sources.append(source)
            elif isinstance(source, Claim):
                sources.extend(source.evidence)
            elif isinstance(source, list) and all(
                    isinstance(s, Evidence) for s in source):
                sources.extend(source)
            else:
                raise SoulError(
                    "E_EVIDENCE_TYPE",
                    "a claim must be supported by evidence, "
                    f"got {type_name(source)} "
                    f"({display(source)})", line,
                    'create the source first: let source = '
                    'evidence "Title" at "locator"')
        if confidence is None:
            confidence = inherited_confidence
        if confidence is not None and not 0.0 <= confidence <= 1.0:
            raise SoulError("E_CONFIDENCE_RANGE",
                            "confidence must be between 0 and 1",
                            line)
        claim = Claim(value=unwrap(raw),
                      evidence=merge_evidence(inherited, sources),
                      confidence=confidence)
        self.emit("claim_created", value=display(claim.value),
                  confidence=confidence,
                  sources=len(claim.evidence))
        return claim

    def cited_value(self, value):
        return isinstance(value, Claim) and value.cited

    def binary_op(self, op, left_raw, right_raw, line):
        left_evidence, left_confidence = provenance_of(left_raw)
        right_evidence, right_confidence = provenance_of(right_raw)
        evidence = merge_evidence(left_evidence, right_evidence)
        confidences = [c for c in (left_confidence, right_confidence)
                       if c is not None]
        confidence = min(confidences) if confidences else None
        left, right = unwrap(left_raw), unwrap(right_raw)
        try:
            if op == "+" and (isinstance(left, str)
                              or isinstance(right, str)):
                if evidence:
                    return Claim(display(left) + display(right),
                                 evidence, confidence)
                return display(left_raw) + display(right_raw)
            if op == "+":
                result = left + right
            elif op == "-":
                result = left - right
            elif op == "*":
                result = left * right
            elif op == "/":
                if right == 0:
                    raise SoulError("E_DIVIDE_BY_ZERO",
                                    "division by zero", line)
                result = left / right
            elif op == "%":
                result = left % right
            elif op == "==":
                return left == right
            elif op == "!=":
                return left != right
            elif op == "<":
                return left < right
            elif op == ">":
                return left > right
            elif op == "<=":
                return left <= right
            elif op == ">=":
                return left >= right
            else:                               # pragma: no cover
                raise SoulError("E_INTERNAL",
                                f"unknown operator {op}", line)
        except TypeError:
            raise SoulError(
                "E_TYPE",
                f"cannot apply {op} to {display(left)} and "
                f"{display(right)}", line)
        if evidence:
            return Claim(result, evidence, confidence)
        return result

    def delegate_call(self, task, requested, budget, timeout, line):
        if not self.can_delegate or "delegate" in self.denied:
            self.emit("delegate_denied", task=task, line=line)
            raise SoulError(
                "E_CAPABILITY", "delegation was not granted", line,
                "add a line near the top: can delegate")
        for cap in requested:
            if not self.allowed(cap):
                self.emit("delegate_denied", task=task, line=line,
                          capability=cap)
                raise SoulError(
                    "E_CAPABILITY_SUBSET",
                    f"a child agent cannot receive {cap!r} "
                    "because the parent does not hold it", line,
                    f"grant the parent first with: can use {cap}, "
                    "or remove it from the delegate call")
        if budget is None:
            budget = 10000
        remaining = self.budget - self.steps
        if budget > remaining:
            raise SoulError(
                "E_BUDGET_EXCEEDED",
                f"delegate budget of {budget} steps exceeds the "
                f"parent's remaining {remaining}", line,
                "lower the delegate budget, or raise the "
                "program budget")
        if self.delegate_depth >= self.max_delegate_depth:
            raise SoulError(
                "E_DELEGATE_DEPTH",
                f"delegation depth limit of "
                f"{self.max_delegate_depth} reached", line,
                "do this work directly instead of delegating "
                "it further")
        if self.delegate is None:
            raise SoulError(
                "E_DELEGATE_UNAVAILABLE",
                "no host delegate handler is registered", line,
                "the host program must register a delegate "
                "handler, or remove the delegate call")
        time_remaining, timeout_code, timeout_label = \
            self.effective_deadline(
                timeout, "E_DELEGATE_TIMEOUT", "delegated task")
        self.emit("delegate_started", task=task,
                  capabilities=list(requested), budget=budget,
                  timeout=time_remaining,
                  depth=self.delegate_depth + 1)
        context = {
            "goal": self.goal,
            "memory": dict(self.memory),
            "depth": self.delegate_depth + 1,
            "context_brief": (self.context_brief()
                              if self.context_entries else None),
        }
        try:
            result = self.call_host(
                self.delegate,
                (task, set(requested), budget, context), {},
                time_remaining)
        except TimeoutError:
            self.emit("delegate_failed", task=task,
                      error=timeout_code)
            raise SoulError(
                timeout_code,
                f"{timeout_label} timed out after "
                f"{time_remaining:g} seconds; Soul stopped "
                "waiting, and the child may still finish in "
                "the background", line,
                "retry the step, add a fallback, or raise "
                "the timeout")
        except SoulError as err:
            self.emit("delegate_failed", task=task, error=err.code)
            raise
        except Exception as exc:
            self.emit("delegate_failed", task=task,
                      error="E_DELEGATE_FAILED")
            raise SoulError(
                "E_DELEGATE_FAILED",
                f"delegated task failed: {exc}", line,
                "retry the step, add a fallback, or narrow "
                "the task")
        self.emit("delegate_completed", task=task,
                  result=display(result))
        return result

    def tool_call(self, name, args, kwargs, line, env):
        if not self.allowed(name):
            self.emit("tool_denied", tool=name, line=line)
            raise SoulError(
                "E_CAPABILITY",
                f"tool {name!r} was not granted", line,
                f"add a line near the top: can use {name}")
        if name not in self.tools:
            raise SoulError(
                "E_TOOL_UNAVAILABLE",
                f"no host tool named {name!r} is registered", line,
                "the host program must register this tool, or "
                "remove the call")
        schema = self.schemas.get(name)
        if schema is not None:
            kwargs = self.bind_tool_inputs(
                name, schema, args, kwargs, line, env)
            args = []
        own_timeout = schema.timeout if schema else None
        remaining, timeout_code, timeout_label = \
            self.effective_deadline(
                own_timeout, "E_TOOL_TIMEOUT", f"tool {name}")
        self.emit("tool_call", tool=name,
                  args=[display(a) for a in args],
                  kwargs={k: display(v)
                          for k, v in kwargs.items()},
                  timeout=remaining)
        started = time.monotonic()
        try:
            result = self.call_host(self.tools[name], args,
                                    kwargs, remaining)
        except TimeoutError:
            elapsed = time.monotonic() - started
            self.emit("tool_timeout", tool=name,
                      elapsed=round(elapsed, 3),
                      limit=remaining, code=timeout_code)
            raise SoulError(
                timeout_code,
                f"{timeout_label} timed out after "
                f"{remaining:g} seconds; Soul stopped waiting, "
                "and the host work may still finish in the "
                "background", line,
                "retry the step, add a fallback, or raise "
                "the timeout; do not assume the tool had no "
                "effect")
        except SoulError:
            raise
        except Exception as exc:
            raise SoulError("E_TOOL_FAILED",
                            f"tool {name} failed: {exc}", line)
        if (schema is not None and schema.output is not None
                and not matches_type(result, schema.output)):
            self.emit("tool_output_rejected", tool=name,
                      expected=format_type(schema.output),
                      actual=type_name(result))
            raise SoulError(
                "E_TOOL_OUTPUT_TYPE",
                f"tool {name} returned {type_name(result)} "
                f"({display(result)}) but its schema promises "
                f"{format_type(schema.output)}", line,
                "do not trust this result; the tool broke its "
                "contract, so retry, fall back, or report it")
        self.emit("tool_result", tool=name, result=display(result))
        return result

    def exec_block(self, stmts, env):
        for stmt in stmts:
            self.exec_stmt(stmt, env)

    def exec_stmt(self, stmt, env):
        kind, line = stmt[0], stmt[1]
        self.tick(line)

        if kind == "goal":
            self.declare_goal(stmt[2])
        elif kind == "can":
            self.grant(stmt[2])
        elif kind == "cannot":
            self.deny(stmt[2])
        elif kind == "can_delegate":
            self.grant_delegate()
        elif kind == "cannot_delegate":
            self.deny_delegate()
        elif kind == "budget":
            self.set_budget(stmt[2])
        elif kind == "budget_time":
            self.set_time_budget(stmt[2])
        elif kind == "schema":
            self.declare_schema(
                stmt[2],
                [(input_name, type_,
                  default if default is not None else NO_DEFAULT)
                 for input_name, type_, default in stmt[3]],
                stmt[4], stmt[5], line)
        elif kind == "let":
            env.vars[stmt[2]] = self.eval(stmt[3], env)
        elif kind == "set":
            env.set_existing(stmt[2], self.eval(stmt[3], env), line)
        elif kind == "say":
            self.say_value(self.eval(stmt[2], env))
        elif kind == "remember":
            self.remember_value(stmt[2], self.eval(stmt[3], env))
        elif kind == "if":
            branch = stmt[3] if truthy(self.eval(stmt[2], env)) else stmt[4]
            self.exec_block(branch, Env(env))
        elif kind == "repeat":
            for _ in range(self.repeat_count(
                    self.eval(stmt[2], env), line)):
                self.tick(line)
                self.exec_block(stmt[3], Env(env))
        elif kind == "while":
            while truthy(self.eval(stmt[2], env)):
                self.tick(line)
                self.exec_block(stmt[3], Env(env))
        elif kind == "fn":
            env.vars[stmt[2]] = SoulFunction(stmt[2], stmt[3],
                                             stmt[4], env)
        elif kind == "return":
            raise ReturnSignal(self.eval(stmt[2], env))
        elif kind == "ensure":
            self.ensure_value(self.eval(stmt[2], env), stmt[3], line)
        elif kind == "approve":
            if self.approve_gate(stmt[2]):
                self.exec_block(stmt[3], Env(env))
        elif kind == "plan":
            name = stmt[2]
            self.emit("plan_started", plan=name)
            try:
                # Steps share the enclosing scope so data flows
                # from one step to the next.
                self.exec_block(stmt[3], env)
            except SoulError as err:
                if err.plan is None:
                    err.plan = name
                self.emit("plan_failed", plan=name, error=err.code,
                          step=err.step)
                raise
            self.emit("plan_completed", plan=name)
        elif kind == "step":
            self.exec_step(stmt, env)
        elif kind == "context_decl":
            self.declare_context(stmt[2], stmt[3], line)
        elif kind == "note":
            self.note_context(stmt[2], self.eval(stmt[3], env), line)
        elif kind == "compact":
            self.compact_context(line)
        elif kind == "report":
            self.report_values(
                [self.eval(item, env) for item in stmt[2]])
        elif kind == "expr":
            self.eval(stmt[2], env)
        else:                                   # pragma: no cover
            raise SoulError("E_INTERNAL", f"unknown statement {kind}",
                            line)

    def count_tokens(self, text):
        if self.token_counter is not None:
            return int(self.token_counter(text))
        # A deterministic estimate, not a model tokenizer. Hosts
        # with a real tokenizer pass token_counter.
        return max(1, (len(text) + 3) // 4) if text else 0

    def context_tokens(self):
        return sum(self.count_tokens(entry.text)
                   for entry in self.context_entries)

    def context_brief(self):
        limit = (f"/{self.context_limit}"
                 if self.context_limit else "")
        lines = [f"Context ({self.context_tokens()}{limit} tokens):"]
        for entry in self.context_entries:
            label = "summary" if entry.summary else entry.policy
            lines.append(f"[{label} {entry.category}] {entry.text}")
        return "\n".join(lines)

    def compact_context(self, line=None):
        """Bring context within its limit: drop drop-policy entries
        oldest first, then summarise summarise-policy groups.
        Keep-policy entries are never dropped or summarised; if
        they alone exceed the limit, that is an error, not a
        silent loss."""
        if self.context_limit is None:
            return
        before = self.context_tokens()
        if before <= self.context_limit:
            return
        dropped = 0
        while self.context_tokens() > self.context_limit:
            index = next(
                (i for i, entry in enumerate(self.context_entries)
                 if entry.policy == "drop"), None)
            if index is None:
                break
            self.context_entries.pop(index)
            dropped += 1
        summarised = 0
        if self.context_tokens() > self.context_limit:
            keep_tokens = sum(
                self.count_tokens(entry.text)
                for entry in self.context_entries
                if entry.policy == "keep")
            budget = self.context_limit - keep_tokens
            categories = []
            for entry in self.context_entries:
                if (entry.policy == "summarise"
                        and entry.category not in categories):
                    categories.append(entry.category)
            if budget <= 0 or not categories:
                self.emit("context_overflow",
                          tokens=self.context_tokens(),
                          limit=self.context_limit)
                raise SoulError(
                    "E_CONTEXT_OVERFLOW",
                    f"kept context alone is {keep_tokens} tokens, "
                    f"over the limit of {self.context_limit}",
                    line,
                    "raise the context limit, or move a category "
                    "from keep to summarise; kept entries are "
                    "never dropped silently")
            share = max(8, budget // len(categories))
            new_entries, done = [], set()
            for entry in self.context_entries:
                if entry.policy != "summarise":
                    new_entries.append(entry)
                    continue
                if entry.category in done:
                    continue
                done.add(entry.category)
                group = [item for item in self.context_entries
                         if item.policy == "summarise"
                         and item.category == entry.category]
                summarised += len(group)
                new_entries.append(ContextEntry(
                    category=entry.category,
                    text=self.summarise_group(
                        entry.category,
                        [item.text for item in group], share),
                    policy="summarise", summary=True))
            self.context_entries = new_entries
        after = self.context_tokens()
        self.emit("context_compacted", before=before, after=after,
                  dropped=dropped, summarised=summarised,
                  limit=self.context_limit)
        if after > self.context_limit:
            self.emit("context_overflow", tokens=after,
                      limit=self.context_limit)
            raise SoulError(
                "E_CONTEXT_OVERFLOW",
                f"context is {after} tokens after compaction, "
                f"over the limit of {self.context_limit}", line,
                "raise the context limit, or move a category "
                "from keep to summarise")

    def summarise_group(self, category, texts, target_tokens):
        if self.summarizer is not None:
            remaining, timeout_code, _ = self.effective_deadline()
            try:
                summary = str(self.call_host(
                    self.summarizer,
                    (category, list(texts), target_tokens), {},
                    remaining))
            except TimeoutError:
                raise SoulError(
                    timeout_code,
                    "host summarizer timed out; Soul stopped "
                    "waiting", None,
                    "raise the step or program time limit, or "
                    "use a faster summarizer")
            except Exception as exc:
                raise SoulError(
                    "E_SUMMARIZER_FAILED",
                    f"host summarizer failed for {category!r}: "
                    f"{exc}", None,
                    "fix the host summarizer, or remove it to use "
                    "the extractive fallback")
        else:
            # Deterministic extractive fallback, labelled as such.
            # It keeps the opening of each entry; it does not
            # pretend to understand them.
            openings = []
            for text in texts:
                # Re-summarising a summary should not nest markers.
                if text.startswith("[extractive summary of "):
                    text = text.split("] ", 1)[-1]
                sentence = text.split(". ")[0].strip()
                openings.append(sentence)
            summary = (f"[extractive summary of {len(texts)} "
                       f"{category} entries] "
                       + "; ".join(openings))
        max_chars = max(32, target_tokens * 4)
        if len(summary) > max_chars:
            summary = summary[:max_chars - 3].rstrip() + "..."
            self.emit("context_summary_truncated",
                      category=category, target_tokens=target_tokens)
        return summary

    def render_report(self, values):
        """Render claims with numbered citations and a source list.
        Uncited claims are marked, never silently presented as
        sourced."""
        sources, numbers = [], {}
        for value in values:
            if isinstance(value, Claim):
                for item in value.evidence:
                    if item.key() not in numbers:
                        numbers[item.key()] = len(sources) + 1
                        sources.append(item)
        lines, uncited = [], 0
        for value in values:
            if isinstance(value, Claim):
                text = display(value.value)
                if value.confidence is not None:
                    text += f" (confidence {value.confidence:.2f})"
                if value.evidence:
                    markers = "".join(
                        f"[{numbers[item.key()]}]"
                        for item in value.evidence)
                    text += f" {markers}"
                else:
                    text += " [uncited]"
                    uncited += 1
                lines.append(text)
            elif isinstance(value, Belief):
                lines.append(f"{display(value.value)} "
                             f"(confidence {value.confidence:.2f}, "
                             f"source: {value.source}) [uncited]")
                uncited += 1
            else:
                lines.append(display(value))
        if sources:
            lines.append("")
            lines.append("Sources:")
            for index, item in enumerate(sources, start=1):
                lines.append(f"[{index}] {item}")
        self.emit("report", claims=len(values),
                  sources=len(sources), uncited=uncited)
        return lines

    def exec_step(self, stmt, env):
        _, line, name, retry, within, body, fallback, timeout = stmt
        self.step_core(
            name, line, retry, within, timeout,
            lambda step_env: self.exec_block(body, step_env),
            (lambda step_env: self.exec_block(fallback, step_env))
            if fallback else None,
            env)

    def step_core(self, name, line, retry, within, timeout,
                  body_fn, fallback_fn, env):
        attempt = 0
        while True:
            attempt += 1
            self.emit("step_started", step=name, attempt=attempt)
            pushed = False
            if within is not None:
                self.step_limits.append(
                    (name, self.steps + within, within))
                pushed = True
            attempt_timeout = timeout
            if attempt_timeout is not None:
                self.time_limits.append(
                    (name, time.monotonic() + attempt_timeout,
                     attempt_timeout))
            try:
                body_fn(env)
            except SoulError as err:
                # Limits govern the attempt, not the fallback.
                if pushed:
                    self.step_limits.pop()
                    pushed = False
                if attempt_timeout is not None:
                    self.time_limits.pop()
                    attempt_timeout = None
                self.emit("step_attempt_failed", step=name,
                          attempt=attempt, error=err.code)
                if attempt <= retry:
                    continue
                if fallback_fn is not None:
                    self.emit("step_fallback", step=name)
                    try:
                        fallback_fn(env)
                    except SoulError as fallback_err:
                        if fallback_err.step is None:
                            fallback_err.step = name
                        self.emit("step_failed", step=name,
                                  error=fallback_err.code)
                        raise
                    self.emit("step_recovered", step=name,
                              attempts=attempt)
                    return
                if err.step is None:
                    err.step = name
                self.emit("step_failed", step=name, error=err.code,
                          attempts=attempt)
                raise
            finally:
                if pushed:
                    self.step_limits.pop()
                if attempt_timeout is not None:
                    self.time_limits.pop()
            self.emit("step_completed", step=name, attempts=attempt)
            return

    def eval(self, node, env):
        kind, line = node[0], node[1]

        if kind == "number":
            return node[2]
        if kind == "string":
            return node[2]
        if kind == "bool":
            return node[2]
        if kind == "none":
            return None
        if kind == "var":
            return env.get(node[2], line)
        if kind == "list":
            return [self.eval(item, env) for item in node[2]]
        if kind == "map":
            return {k: self.eval(v, env) for k, v in node[2]}
        if kind == "recall":
            return self.recall_value(node[2])
        if kind == "believe":
            return self.make_belief(self.eval(node[2], env),
                                    node[3], node[4], line)
        if kind == "not":
            return not truthy(self.eval(node[2], env))
        if kind == "neg":
            return self.neg_value(self.eval(node[2], env))
        if kind == "binop":
            return self.eval_binop(node, env)
        if kind == "index":
            return self.index_value(self.eval(node[2], env),
                                    self.eval(node[3], env), line)
        if kind == "member":
            return self.member_value(self.eval(node[2], env),
                                     node[3], line)
        if kind == "call":
            fn = env.get(node[2], line)
            args = [self.eval(a, env) for a in node[3]]
            kwargs = {k: self.eval(v, env)
                      for k, v in node[4].items()}
            return self.call_function(fn, node[2], args, kwargs,
                                      line)
        if kind == "context_value":
            return self.context_value_of(node[2])
        if kind == "evidence":
            return self.make_evidence(
                self.eval(node[2], env), self.eval(node[3], env),
                self.eval(node[4], env) if node[4] else None, line)
        if kind == "claim":
            return self.make_claim(
                self.eval(node[2], env),
                [self.eval(source, env) for source in node[3]],
                node[4], line)
        if kind == "cited":
            return self.cited_value(self.eval(node[2], env))
        if kind == "delegate":
            return self.delegate_call(node[2], node[3], node[4],
                                      node[5], line)
        if kind == "tool":
            args = [self.eval(a, env) for a in node[3]]
            kwargs = {k: self.eval(v, env)
                      for k, v in node[4].items()}
            return self.tool_call(node[2], args, kwargs, line, env)

        raise SoulError("E_INTERNAL", f"unknown expression {kind}",
                        line)

    def bind_tool_inputs(self, name, schema, args, kwargs, line, env):
        """Bind and type check tool arguments against the schema.
        Runs before the tool is called, so a bad call has no effect."""
        expected = schema.describe_inputs()
        if len(args) > len(schema.inputs):
            raise SoulError(
                "E_TOOL_INPUT",
                f"tool {name} takes {len(schema.inputs)} input(s) "
                f"({expected}) but got {len(args)} positional "
                "arguments", line,
                f"call it as: tool {name}({expected})")
        bound = {}
        for (input_name, _, _), value in zip(schema.inputs, args):
            bound[input_name] = value
        known = {input_name for input_name, _, _ in schema.inputs}
        for key, value in kwargs.items():
            if key not in known:
                raise SoulError(
                    "E_TOOL_INPUT",
                    f"tool {name} has no input named {key!r}", line,
                    f"its inputs are: {expected}")
            if key in bound:
                raise SoulError(
                    "E_TOOL_INPUT",
                    f"input {key!r} of tool {name} was given twice",
                    line, "pass each input once")
            bound[key] = value
        for input_name, type_, default in schema.inputs:
            if input_name not in bound:
                if default is NO_DEFAULT:
                    raise SoulError(
                        "E_TOOL_INPUT",
                        f"tool {name} is missing required input "
                        f"{input_name!r}", line,
                        f"its inputs are: {expected}")
                if isinstance(default, DefaultThunk):
                    bound[input_name] = default.fn(env)
                elif (isinstance(default, tuple) and len(default) >= 2
                        and isinstance(default[1], int)):
                    bound[input_name] = self.eval(default, env)
                elif isinstance(default, list):
                    bound[input_name] = list(default)
                elif isinstance(default, dict):
                    bound[input_name] = dict(default)
                else:
                    bound[input_name] = default
            value = bound[input_name]
            if not matches_type(value, type_):
                self.emit("tool_input_rejected", tool=name,
                          input=input_name,
                          expected=format_type(type_),
                          actual=type_name(value))
                raise SoulError(
                    "E_TOOL_INPUT_TYPE",
                    f"input {input_name!r} of tool {name} must be "
                    f"{format_type(type_)} but got "
                    f"{type_name(value)} ({display(value)})", line,
                    f"fix the argument; the tool was not called. "
                    f"Its inputs are: {expected}")
        return bound

    def eval_binop(self, node, env):
        _, line, op, left_node, right_node = node
        if op == "and":
            return (truthy(self.eval(left_node, env))
                    and truthy(self.eval(right_node, env)))
        if op == "or":
            return (truthy(self.eval(left_node, env))
                    or truthy(self.eval(right_node, env)))
        return self.binary_op(op, self.eval(left_node, env),
                              self.eval(right_node, env), line)


def run_source(source, tools=None, memory=None, approve=None,
               output=None, delegate=None, schemas=None,
               summarizer=None, token_counter=None):
    runtime = SoulRuntime(tools=tools or {}, memory=memory or {},
                          approve=approve, output=output,
                          delegate=delegate, schemas=schemas or {},
                          summarizer=summarizer,
                          token_counter=token_counter)
    return runtime.run(source)


# ---------------------------------------------------------------- checker

def _literal_value(node):
    """(True, value) when an AST node is a plain literal the checker
    can type check statically, else (False, None)."""
    if not isinstance(node, tuple) or len(node) < 2:
        return False, None
    kind = node[0]
    if kind in ("number", "string", "bool"):
        return True, node[2]
    if kind == "none":
        return True, None
    if kind == "neg":
        ok, value = _literal_value(node[2])
        return (ok and isinstance(value, (int, float))), \
            (-value if ok else None)
    if kind == "list":
        values = []
        for item in node[2]:
            ok, value = _literal_value(item)
            if not ok:
                return False, None
            values.append(value)
        return True, values
    if kind == "map":
        values = {}
        for key, item in node[2]:
            ok, value = _literal_value(item)
            if not ok:
                return False, None
            values[key] = value
        return True, values
    if kind == "believe":
        ok, value = _literal_value(node[2])
        if ok:
            return True, Belief(value, node[3], node[4])
    return False, None


def check_source(source, tools=None, schemas=None):
    """Static pass an agent runs before executing: parse, then audit
    every tool call and delegate against the grants and schemas
    declared before it. Grants and schemas belong near the top of
    the program, before use. Declaring a schema also tells the
    checker the host provides that tool. Literal arguments are
    type checked here; the rest are checked at call time."""
    program = parse(source)
    granted, denied, problems = set(), set(), []
    state = {"can_delegate": False}
    known_schemas = builtin_schemas()
    for name, spec in (schemas or {}).items():
        known_schemas[name] = schema_from_host(spec)
    declared = set()
    host_tools = set(tools or ())

    def probe():
        runtime = SoulRuntime(approve=lambda _: False,
                              output=lambda _: None)
        runtime.capabilities = granted
        runtime.denied = denied
        return runtime

    def problem(code, message, line, hint):
        problems.append({"error": code, "message": message,
                         "line": line, "hint": hint})

    def check_tool_call(node):
        name, line, args, kwargs = node[2], node[1], node[3], node[4]
        schema = known_schemas.get(name)
        if schema is None:
            return
        expected = schema.describe_inputs()
        if len(args) > len(schema.inputs):
            problem("E_TOOL_INPUT",
                    f"tool {name} takes {len(schema.inputs)} "
                    f"input(s) ({expected}) but got {len(args)} "
                    "positional arguments", line,
                    f"call it as: tool {name}({expected})")
            return
        bound = {}
        for (input_name, type_, _), arg in zip(schema.inputs, args):
            bound[input_name] = (type_, arg)
        known = {input_name for input_name, _, _ in schema.inputs}
        for key, arg in kwargs.items():
            if key not in known:
                problem("E_TOOL_INPUT",
                        f"tool {name} has no input named {key!r}",
                        line, f"its inputs are: {expected}")
            elif key in bound:
                problem("E_TOOL_INPUT",
                        f"input {key!r} of tool {name} was given "
                        "twice", line, "pass each input once")
            else:
                type_ = next(t for n, t, _ in schema.inputs
                             if n == key)
                bound[key] = (type_, arg)
        for input_name, type_, default in schema.inputs:
            if input_name not in bound:
                if default is NO_DEFAULT:
                    problem("E_TOOL_INPUT",
                            f"tool {name} is missing required "
                            f"input {input_name!r}", line,
                            f"its inputs are: {expected}")
                continue
            _, arg = bound[input_name]
            ok, value = _literal_value(arg)
            if ok and not matches_type(value, type_):
                problem("E_TOOL_INPUT_TYPE",
                        f"input {input_name!r} of tool {name} must "
                        f"be {format_type(type_)} but got "
                        f"{type_name(value)} ({display(value)})",
                        line,
                        f"fix the argument. Its inputs are: "
                        f"{expected}")

    def walk(node):
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
            return
        if not isinstance(node, tuple) or not node:
            return
        if len(node) < 2 or not isinstance(node[1], int):
            # a map pair or similar small tuple, not an AST node
            for item in node:
                walk(item)
            return
        kind = node[0]
        if kind == "can":
            granted.update(node[2])
            return
        if kind == "cannot":
            denied.update(node[2])
            return
        if kind == "can_delegate":
            state["can_delegate"] = True
            return
        if kind == "cannot_delegate":
            state["can_delegate"] = False
            denied.add("delegate")
            return
        if kind == "schema":
            name, line = node[2], node[1]
            declared_schema = ToolSchema(
                inputs=[(input_name, type_,
                         default if default is not None
                         else NO_DEFAULT)
                        for input_name, type_, default in node[3]],
                output=node[4], timeout=node[5])
            existing = known_schemas.get(name)
            if existing is not None and not schemas_equal(
                    existing, declared_schema):
                problem("E_SCHEMA_MISMATCH",
                        f"declared schema for {name!r} does not "
                        "match the host contract", line,
                        f"the host expects input "
                        f"{existing.describe_inputs()} and output "
                        f"{format_type(existing.output)}; align "
                        "the declaration with it")
            elif existing is None:
                known_schemas[name] = declared_schema
            declared.add(name)
            for _, _, default in node[3]:
                if default is not None:
                    walk(default)
            return
        if kind == "tool":
            name, line = node[2], node[1]
            runtime = probe()
            if not runtime.allowed(name):
                problem("E_CAPABILITY",
                        f"tool {name!r} was not granted", line,
                        f"add a line near the top: can use {name}")
            elif (name not in runtime.tools
                    and name not in host_tools
                    and name not in declared):
                problem("E_TOOL_UNAVAILABLE",
                        f"no host tool named {name!r} is registered",
                        line,
                        "the host program must register this tool, "
                        "or declare its schema in the program")
            check_tool_call(node)
        if kind == "delegate":
            line, requested = node[1], node[3]
            if not state["can_delegate"] or "delegate" in denied:
                problem("E_CAPABILITY",
                        "delegation was not granted", line,
                        "add a line near the top: can delegate")
            runtime = probe()
            for cap in requested:
                if not runtime.allowed(cap):
                    problem(
                        "E_CAPABILITY_SUBSET",
                        f"a child agent cannot receive {cap!r} "
                        "because the parent does not hold it", line,
                        f"grant the parent first with: can use {cap}, "
                        "or remove it from the delegate call")
        if kind == "claim":
            for source in node[3]:
                ok, value = _literal_value(source)
                if ok and not isinstance(value, Evidence):
                    problem(
                        "E_EVIDENCE_TYPE",
                        "a claim must be supported by evidence, "
                        f"got {type_name(value)} "
                        f"({display(value)})", node[1],
                        'create the source first: let source = '
                        'evidence "Title" at "locator"')
        if kind == "evidence":
            for label, part in (("title", node[2]),
                                ("locator", node[3]),
                                ("quote", node[4])):
                if part is None:
                    continue
                ok, value = _literal_value(part)
                if ok and (not isinstance(value, str)
                           or not value.strip()):
                    problem(
                        "E_EVIDENCE_TYPE",
                        f"evidence {label} must be non-empty "
                        f"text, got {type_name(value)}", node[1],
                        'write: evidence "Title" at "locator" '
                        'quote "exact words"')
        for part in node[2:]:
            walk(part)

    walk(program)
    return problems


# ---------------------------------------------------------------- CLI

# ---------------------------------------------------------------- compiler

class _Codegen:
    """Soul AST to readable Python.

    Control flow, scoping, and expression evaluation become real
    Python. Effects and value semantics call the same runtime
    primitives the interpreter calls, so compiled and interpreted
    programs cannot drift apart in what they do. The generated
    module needs soul.py on the Python path; it is not a
    standalone binary and does not pretend to be one.
    """

    def __init__(self):
        self.lines = []
        self.counter = 0

    def fresh(self, prefix):
        self.counter += 1
        return f"{prefix}_{self.counter}"

    def emit(self, indent, text=""):
        self.lines.append("    " * indent + text if text else "")

    def compile_program(self, program):
        self.emit(0, '"""Compiled from Soul by soul.py compile.')
        self.emit(0, "")
        self.emit(0, "Requires the Soul runtime (soul.py) on the "
                     "Python path.")
        self.emit(0, "Capabilities, tools, tracing, budgets, and "
                     "timeouts are")
        self.emit(0, "enforced by the runtime exactly as in the "
                     "interpreter.")
        self.emit(0, '"""')
        self.emit(0)
        self.emit(0, "from soul import (DefaultThunk, Env, "
                     "NO_DEFAULT,")
        self.emit(0, "                  ReturnSignal, SoulError, "
                     "SoulRuntime, truthy)")
        self.emit(0)
        self.emit(0)
        self.emit(0, "def run(runtime=None, **host):")
        self.emit(1, "rt = runtime if runtime is not None else "
                     "SoulRuntime(**host)")
        self.emit(1, "env = Env()")
        self.emit(1, "try:")
        self.block(program, "env", 2)
        self.emit(1, "except ReturnSignal:")
        self.emit(2, "pass")
        self.emit(1, "return rt")
        self.emit(0)
        self.emit(0)
        self.emit(0, "def main(**host):")
        self.emit(1, "return run(**host)")
        self.emit(0)
        self.emit(0)
        self.emit(0, 'if __name__ == "__main__":')
        self.emit(1, "main()")
        return "\n".join(self.lines) + "\n"

    def block(self, stmts, env, indent):
        if not stmts:
            self.emit(indent, "pass")
            return
        for stmt in stmts:
            self.statement(stmt, env, indent)

    def child_block(self, stmts, env, indent):
        child = self.fresh("env")
        self.emit(indent, f"{child} = Env({env})")
        self.block(stmts, child, indent)
        return child

    def statement(self, stmt, env, indent):
        kind, line = stmt[0], stmt[1]
        self.emit(indent, f"rt.tick({line})")
        expr = lambda node: self.expression(node, env)

        if kind == "goal":
            self.emit(indent, f"rt.declare_goal({stmt[2]!r})")
        elif kind == "can":
            self.emit(indent, f"rt.grant({list(stmt[2])!r})")
        elif kind == "cannot":
            self.emit(indent, f"rt.deny({list(stmt[2])!r})")
        elif kind == "can_delegate":
            self.emit(indent, "rt.grant_delegate()")
        elif kind == "cannot_delegate":
            self.emit(indent, "rt.deny_delegate()")
        elif kind == "budget":
            self.emit(indent, f"rt.set_budget({stmt[2]!r})")
        elif kind == "budget_time":
            self.emit(indent, f"rt.set_time_budget({stmt[2]!r})")
        elif kind == "schema":
            inputs = []
            for input_name, type_, default in stmt[3]:
                if default is None:
                    default_code = "NO_DEFAULT"
                else:
                    default_code = (
                        f"DefaultThunk(lambda {env}: "
                        f"{self.expression(default, env)})")
                inputs.append(
                    f"({input_name!r}, {type_!r}, {default_code})")
            self.emit(indent,
                      f"rt.declare_schema({stmt[2]!r}, "
                      f"[{', '.join(inputs)}], {stmt[4]!r}, "
                      f"{stmt[5]!r}, {line})")
        elif kind == "let":
            self.emit(indent,
                      f"{env}.vars[{stmt[2]!r}] = {expr(stmt[3])}")
        elif kind == "set":
            self.emit(indent,
                      f"{env}.set_existing({stmt[2]!r}, "
                      f"{expr(stmt[3])}, {line})")
        elif kind == "say":
            self.emit(indent, f"rt.say_value({expr(stmt[2])})")
        elif kind == "remember":
            self.emit(indent,
                      f"rt.remember_value({stmt[2]!r}, "
                      f"{expr(stmt[3])})")
        elif kind == "if":
            self.emit(indent,
                      f"if truthy({expr(stmt[2])}):")
            self.child_block(stmt[3], env, indent + 1)
            if stmt[4]:
                self.emit(indent, "else:")
                self.child_block(stmt[4], env, indent + 1)
        elif kind == "repeat":
            self.emit(indent,
                      f"for _ in range(rt.repeat_count("
                      f"{expr(stmt[2])}, {line})):")
            self.emit(indent + 1, f"rt.tick({line})")
            self.child_block(stmt[3], env, indent + 1)
        elif kind == "while":
            self.emit(indent, f"while truthy({expr(stmt[2])}):")
            self.emit(indent + 1, f"rt.tick({line})")
            self.child_block(stmt[3], env, indent + 1)
        elif kind == "fn":
            fn_name = self.fresh("_soul_fn")
            self.emit(indent, f"def {fn_name}({env}):")
            self.block(stmt[4], env, indent + 1)
            self.emit(indent,
                      f"{env}.vars[{stmt[2]!r}] = "
                      f"rt.make_function({stmt[2]!r}, "
                      f"{list(stmt[3])!r}, {fn_name}, {env})")
        elif kind == "return":
            self.emit(indent,
                      f"raise ReturnSignal({expr(stmt[2])})")
        elif kind == "ensure":
            self.emit(indent,
                      f"rt.ensure_value({expr(stmt[2])}, "
                      f"{stmt[3]!r}, {line})")
        elif kind == "approve":
            self.emit(indent,
                      f"if rt.approve_gate({stmt[2]!r}):")
            self.child_block(stmt[3], env, indent + 1)
        elif kind == "plan":
            err = self.fresh("_err")
            self.emit(indent,
                      f"rt.emit('plan_started', plan={stmt[2]!r})")
            self.emit(indent, "try:")
            self.block(stmt[3], env, indent + 1)
            self.emit(indent, f"except SoulError as {err}:")
            self.emit(indent + 1, f"if {err}.plan is None:")
            self.emit(indent + 2, f"{err}.plan = {stmt[2]!r}")
            self.emit(indent + 1,
                      f"rt.emit('plan_failed', plan={stmt[2]!r}, "
                      f"error={err}.code, step={err}.step)")
            self.emit(indent + 1, "raise")
            self.emit(indent,
                      f"rt.emit('plan_completed', plan={stmt[2]!r})")
        elif kind == "step":
            _, _, name, retry, within, body, fallback, timeout = stmt
            body_fn = self.fresh("_soul_step")
            self.emit(indent, f"def {body_fn}({env}):")
            self.block(body, env, indent + 1)
            if fallback:
                fallback_fn = self.fresh("_soul_fallback")
                self.emit(indent, f"def {fallback_fn}({env}):")
                self.block(fallback, env, indent + 1)
            else:
                fallback_fn = "None"
            self.emit(indent,
                      f"rt.step_core({name!r}, {line}, {retry}, "
                      f"{within!r}, {timeout!r}, {body_fn}, "
                      f"{fallback_fn}, {env})")
        elif kind == "context_decl":
            self.emit(indent,
                      f"rt.declare_context({stmt[2]!r}, "
                      f"{dict(stmt[3])!r}, {line})")
        elif kind == "note":
            self.emit(indent,
                      f"rt.note_context({stmt[2]!r}, "
                      f"{expr(stmt[3])}, {line})")
        elif kind == "compact":
            self.emit(indent, f"rt.compact_context({line})")
        elif kind == "report":
            items = ", ".join(expr(item) for item in stmt[2])
            self.emit(indent, f"rt.report_values([{items}])")
        elif kind == "expr":
            self.emit(indent, expr(stmt[2]))
        else:                                   # pragma: no cover
            raise SoulError("E_INTERNAL",
                            f"cannot compile statement {kind}",
                            line)

    def expression(self, node, env):
        kind, line = node[0], node[1]
        expr = lambda child: self.expression(child, env)

        if kind in ("number", "string", "bool"):
            return repr(node[2])
        if kind == "none":
            return "None"
        if kind == "var":
            return f"{env}.get({node[2]!r}, {line})"
        if kind == "list":
            return "[" + ", ".join(expr(i) for i in node[2]) + "]"
        if kind == "map":
            inner = ", ".join(f"{k!r}: {expr(v)}"
                              for k, v in node[2])
            return "{" + inner + "}"
        if kind == "recall":
            return f"rt.recall_value({node[2]!r})"
        if kind == "believe":
            return (f"rt.make_belief({expr(node[2])}, {node[3]!r}, "
                    f"{node[4]!r}, {line})")
        if kind == "not":
            return f"(not truthy({expr(node[2])}))"
        if kind == "neg":
            return f"rt.neg_value({expr(node[2])})"
        if kind == "binop":
            op = node[2]
            if op == "and":
                return (f"(truthy({expr(node[3])}) and "
                        f"truthy({expr(node[4])}))")
            if op == "or":
                return (f"(truthy({expr(node[3])}) or "
                        f"truthy({expr(node[4])}))")
            return (f"rt.binary_op({op!r}, {expr(node[3])}, "
                    f"{expr(node[4])}, {line})")
        if kind == "index":
            return (f"rt.index_value({expr(node[2])}, "
                    f"{expr(node[3])}, {line})")
        if kind == "member":
            return (f"rt.member_value({expr(node[2])}, "
                    f"{node[3]!r}, {line})")
        if kind == "call":
            args = ", ".join(expr(a) for a in node[3])
            kwargs = ", ".join(f"{k!r}: {expr(v)}"
                               for k, v in node[4].items())
            return (f"rt.call_function({env}.get({node[2]!r}, "
                    f"{line}), {node[2]!r}, [{args}], "
                    f"{{{kwargs}}}, {line})")
        if kind == "context_value":
            return f"rt.context_value_of({node[2]!r})"
        if kind == "evidence":
            quote = expr(node[4]) if node[4] else "None"
            return (f"rt.make_evidence({expr(node[2])}, "
                    f"{expr(node[3])}, {quote}, {line})")
        if kind == "claim":
            sources = ", ".join(expr(s) for s in node[3])
            return (f"rt.make_claim({expr(node[2])}, [{sources}], "
                    f"{node[4]!r}, {line})")
        if kind == "cited":
            return f"rt.cited_value({expr(node[2])})"
        if kind == "delegate":
            return (f"rt.delegate_call({node[2]!r}, "
                    f"{list(node[3])!r}, {node[4]!r}, "
                    f"{node[5]!r}, {line})")
        if kind == "tool":
            args = ", ".join(expr(a) for a in node[3])
            kwargs = ", ".join(f"{k!r}: {expr(v)}"
                               for k, v in node[4].items())
            return (f"rt.tool_call({node[2]!r}, [{args}], "
                    f"{{{kwargs}}}, {line}, {env})")
        raise SoulError("E_INTERNAL",
                        f"cannot compile expression {kind}", line)


def compile_source(source, check=True, tools=None, schemas=None):
    """Compile Soul source to Python source.

    With check=True (the default) the capability and schema audit
    runs first and compilation refuses a program that fails it,
    raising the first problem as a SoulError with every problem
    attached as .problems. Compiling is not a way around the
    checker.
    """
    if check:
        problems = check_source(source, tools=tools,
                                schemas=schemas)
        if problems:
            first = problems[0]
            err = SoulError(first["error"], first["message"],
                            first["line"], first["hint"])
            err.problems = problems
            raise err
    return _Codegen().compile_program(parse(source))


# ---------------------------------------------------------------- language server

SOUL_KEYWORD_DOCS = {
    "goal": 'goal "text" declares what the program is trying to '
            "achieve. Intent comes first.",
    "can": "can use web.search grants a tool capability. Tools "
           "are denied by default. can delegate grants delegation.",
    "cannot": "cannot spend, send denies capabilities. A denial "
              "overrides any grant.",
    "budget": "budget steps N stops runaway loops. budget time "
              "30 seconds bounds wall-clock time.",
    "let": "let name = value defines a variable in this scope.",
    "set": "set name = value updates an existing variable, "
           "walking outward through scopes.",
    "say": "say value writes a line of output and traces it.",
    "remember": "remember key = value stores a value in agent "
                "memory. Claims keep their citations.",
    "recall": "recall key reads agent memory, or none if absent.",
    "believe": 'believe value confidence 0.8 because "source" '
               "makes uncertainty a value with provenance.",
    "ensure": 'ensure condition else "message" verifies the '
              "program's own work and stops loudly if it fails.",
    "approve": 'approve "description" { ... } gates the block '
               "behind a human yes. Deadlines pause while waiting.",
    "plan": 'plan "Name" { steps } groups named steps. Errors '
            "carry the plan and step names.",
    "step": 'step "Name" retry 2 timeout 5 seconds within 500 '
            "steps { ... } fallback { ... } declares recovery "
            "before failure.",
    "fallback": "fallback { ... } runs when a step fails after "
                "its retries.",
    "delegate": 'delegate "task" can use web.search budget steps '
                "5000 timeout 2 minutes hands work to a child "
                "agent with a subset of the parent's grants.",
    "tool": "tool name(args) calls a host tool. A schema "
            "declaration, tool name { input x: text output "
            "list<text> timeout 5 seconds }, types the contract.",
    "evidence": 'evidence "Title" at "locator" quote "exact '
                'words" creates a source a claim can cite.',
    "claim": "claim value supported by source confidence 0.9 "
             "attaches evidence. Citations propagate through "
             "computation.",
    "cited": "cited value is true only for a claim with at least "
             "one source. Gate reports with ensure cited x.",
    "report": "report a, b renders claims with numbered "
              "citations and marks uncited claims.",
    "context": "context limit 4000 tokens { keep decisions "
               "summarise findings drop raw } declares context "
               "policy before it fills.",
    "note": "note category value adds a context entry under its "
            "declared policy.",
    "compact": "compact context applies the declared keep, "
               "summarise, and drop policy now.",
    "fn": "fn name(params) { ... } defines a function that "
          "captures its defining scope.",
    "return": "return value leaves the function with a value.",
    "if": "if condition { ... } else { ... }",
    "repeat": "repeat N times { ... }",
    "while": "while condition { ... }",
    "timeout": "timeout 5 seconds bounds a tool, step, or "
               "delegated task. A timeout means Soul stops "
               "waiting; host work may still finish.",
}

SOUL_SNIPPETS = [
    ("plan with steps",
     'plan "${1:Plan name}" {\n    step "${2:Step name}" '
     'retry ${3:1} {\n        $0\n    } fallback {\n'
     '        say "Step failed. Reporting plainly."\n    }\n}'),
    ("tool schema",
     "tool ${1:web.search} {\n    input ${2:query}: text\n"
     "    output list<text>\n    timeout ${3:5} seconds\n}"),
    ("context block",
     "context limit ${1:4000} tokens {\n    keep decisions, "
     "constraints\n    summarise findings\n    drop raw\n}"),
    ("evidence claim",
     'let source = evidence "${1:Title}" at "${2:locator}"\n'
     'let finding = claim "${3:claim}" supported by source '
     "confidence ${4:0.9}"),
    ("approve gate",
     'approve "${1:Describe the action}" {\n    $0\n}'),
    ("delegate task",
     'delegate "${1:Task}" can use ${2:text.upper} '
     "budget steps ${3:5000} timeout ${4:2} minutes"),
]


class SoulLanguageServer:
    """Language Server Protocol over stdio.

    Diagnostics come from the same checker the CLI and compiler
    use, so an editor, an agent, and the compiler all see the
    same problems with the same codes and repair hints. The
    server never executes the program it is checking.
    """

    def __init__(self):
        self.documents = {}
        self.shutdown_requested = False
        self.should_exit = False

    # -- transport

    def serve(self, reader, writer):
        while not self.should_exit:
            message = self._read_message(reader)
            if message is None:
                break
            for response in self.handle(message):
                self._write_message(writer, response)
        return 0 if self.shutdown_requested else 1

    @staticmethod
    def _read_message(reader):
        headers = {}
        while True:
            line = reader.readline()
            if not line:
                return None
            line = line.strip()
            if not line:
                break
            name, _, value = line.partition(b":")
            headers[name.strip().lower()] = value.strip()
        length = int(headers.get(b"content-length", b"0"))
        if length <= 0:
            return None
        body = reader.read(length)
        if not body:
            return None
        try:
            return json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {"jsonrpc": "2.0", "id": None,
                    "method": "$/parseError"}

    @staticmethod
    def _write_message(writer, message):
        body = json.dumps(message).encode("utf-8")
        writer.write(b"Content-Length: "
                     + str(len(body)).encode("ascii")
                     + b"\r\n\r\n" + body)
        writer.flush()

    # -- protocol

    def handle(self, message):
        method = message.get("method", "")
        params = message.get("params") or {}
        request_id = message.get("id")

        if method == "$/parseError":
            return [self._error(None, -32700, "parse error")]
        if method == "initialize":
            return [self._result(request_id, {
                "capabilities": {
                    "textDocumentSync": 1,
                    "hoverProvider": True,
                    "completionProvider": {
                        "triggerCharacters": [".", " "]},
                    "definitionProvider": True,
                    "documentSymbolProvider": True,
                },
                "serverInfo": {"name": "soul-language-server",
                               "version": "0.8"},
            })]
        if method == "initialized":
            return []
        if method == "shutdown":
            self.shutdown_requested = True
            return [self._result(request_id, None)]
        if method == "exit":
            self.should_exit = True
            return []
        if method in ("textDocument/didOpen",
                      "textDocument/didChange"):
            document = params.get("textDocument") or {}
            uri = document.get("uri", "")
            if method.endswith("didOpen"):
                text = document.get("text", "")
            else:
                changes = params.get("contentChanges") or [{}]
                text = changes[-1].get("text", "")
            self.documents[uri] = text
            return [self._diagnostics(uri, text)]
        if method == "textDocument/didClose":
            uri = (params.get("textDocument") or {}).get("uri", "")
            self.documents.pop(uri, None)
            return [{"jsonrpc": "2.0",
                     "method": "textDocument/publishDiagnostics",
                     "params": {"uri": uri, "diagnostics": []}}]
        if method == "textDocument/hover":
            return [self._result(request_id,
                                 self._hover(params))]
        if method == "textDocument/completion":
            return [self._result(request_id,
                                 self._completion(params))]
        if method == "textDocument/definition":
            return [self._result(request_id,
                                 self._definition(params))]
        if method == "textDocument/documentSymbol":
            return [self._result(request_id,
                                 self._symbols(params))]
        if request_id is not None:
            return [self._error(request_id, -32601,
                                f"method not found: {method}")]
        return []

    @staticmethod
    def _result(request_id, result):
        return {"jsonrpc": "2.0", "id": request_id,
                "result": result}

    @staticmethod
    def _error(request_id, code, message):
        return {"jsonrpc": "2.0", "id": request_id,
                "error": {"code": code, "message": message}}

    # -- features

    def _diagnostics(self, uri, text):
        try:
            problems = check_source(text)
        except SoulError as err:
            problems = [err.to_dict()]
        lines = text.splitlines()
        diagnostics = []
        for problem in problems:
            line_index = max(0, (problem.get("line") or 1) - 1)
            line_text = (lines[line_index]
                         if line_index < len(lines) else "")
            message = problem["message"]
            if problem.get("hint"):
                message += f"\nFix: {problem['hint']}"
            diagnostics.append({
                "range": {
                    "start": {"line": line_index, "character": 0},
                    "end": {"line": line_index,
                            "character": len(line_text)},
                },
                "severity": 1,
                "code": problem["error"],
                "source": "soul",
                "message": message,
            })
        return {"jsonrpc": "2.0",
                "method": "textDocument/publishDiagnostics",
                "params": {"uri": uri,
                           "diagnostics": diagnostics}}

    def _document_and_word(self, params):
        uri = (params.get("textDocument") or {}).get("uri", "")
        text = self.documents.get(uri, "")
        position = params.get("position") or {}
        lines = text.splitlines()
        line_index = position.get("line", 0)
        character = position.get("character", 0)
        if not 0 <= line_index < len(lines):
            return uri, text, "", None
        line_text = lines[line_index]
        pattern = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
        for match in pattern.finditer(line_text):
            if match.start() <= character <= match.end():
                return uri, text, match.group(), {
                    "start": {"line": line_index,
                              "character": match.start()},
                    "end": {"line": line_index,
                            "character": match.end()},
                }
        return uri, text, "", None

    def _hover(self, params):
        _, text, word, word_range = self._document_and_word(params)
        if not word:
            return None
        head = word.split(".")[0]
        if word in SOUL_KEYWORD_DOCS or head in SOUL_KEYWORD_DOCS:
            doc = SOUL_KEYWORD_DOCS.get(word,
                                        SOUL_KEYWORD_DOCS[head])
            return {"contents": {"kind": "markdown",
                                 "value": f"**{head}**\n\n{doc}"},
                    "range": word_range}
        schemas = builtin_schemas()
        if word in schemas:
            schema = schemas[word]
            return {"contents": {
                "kind": "markdown",
                "value": f"**tool {word}**\n\n"
                         f"input {schema.describe_inputs()}\n\n"
                         f"output {format_type(schema.output)}"},
                "range": word_range}
        definition = self._find_definition(text, word)
        if definition is not None:
            line_index, line_text = definition
            return {"contents": {
                "kind": "markdown",
                "value": f"Defined on line {line_index + 1}:\n\n"
                         f"```soul\n{line_text.strip()}\n```"},
                "range": word_range}
        return None

    def _completion(self, params):
        uri = (params.get("textDocument") or {}).get("uri", "")
        text = self.documents.get(uri, "")
        items = []
        for word, doc in sorted(SOUL_KEYWORD_DOCS.items()):
            items.append({"label": word, "kind": 14,
                          "detail": "Soul keyword",
                          "documentation": doc})
        for label, snippet in SOUL_SNIPPETS:
            items.append({"label": label, "kind": 15,
                          "detail": "Soul snippet",
                          "insertText": snippet,
                          "insertTextFormat": 2})
        tools = set(builtin_schemas())
        for match in re.finditer(
                r"\bcan use\s+([A-Za-z_][\w.*]*(?:\s*,\s*"
                r"[A-Za-z_][\w.*]*)*)", text):
            for name in match.group(1).split(","):
                tools.add(name.strip())
        for match in re.finditer(r"\btool\s+([A-Za-z_][\w.]*)",
                                 text):
            tools.add(match.group(1))
        for name in sorted(tools):
            items.append({"label": name, "kind": 3,
                          "detail": "Soul tool"})
        for match in re.finditer(
                r"\b(?:let|fn)\s+([A-Za-z_]\w*)", text):
            items.append({"label": match.group(1), "kind": 6,
                          "detail": "defined in this program"})
        return {"isIncomplete": False, "items": items}

    @staticmethod
    def _find_definition(text, word):
        name = word.split(".")[0]
        pattern = re.compile(
            r"\b(?:let|fn|remember)\s+" + re.escape(name) + r"\b")
        for index, line_text in enumerate(text.splitlines()):
            if pattern.search(line_text):
                return index, line_text
        return None

    def _definition(self, params):
        uri, text, word, _ = self._document_and_word(params)
        if not word:
            return None
        definition = self._find_definition(text, word)
        if definition is None:
            return None
        line_index, line_text = definition
        start = line_text.find(word.split(".")[0])
        return {"uri": uri, "range": {
            "start": {"line": line_index,
                      "character": max(0, start)},
            "end": {"line": line_index,
                    "character": max(0, start) + len(word)},
        }}

    def _symbols(self, params):
        uri = (params.get("textDocument") or {}).get("uri", "")
        text = self.documents.get(uri, "")
        symbols = []
        patterns = [
            (r'\bgoal\s+"([^"]*)"', 15, "goal"),
            (r"\bfn\s+([A-Za-z_]\w*)", 12, "function"),
            (r'\bplan\s+"([^"]*)"', 5, "plan"),
            (r'\bstep\s+"([^"]*)"', 6, "step"),
            (r"\btool\s+([A-Za-z_][\w.]*)\s*\{", 11, "tool schema"),
            (r"\bcontext\b", 5, "context"),
        ]
        for index, line_text in enumerate(text.splitlines()):
            for pattern, kind, detail in patterns:
                match = re.search(pattern, line_text)
                if match:
                    name = (match.group(1)
                            if match.groups() else detail)
                    symbols.append({
                        "name": name, "detail": detail,
                        "kind": kind,
                        "range": {
                            "start": {"line": index,
                                      "character": 0},
                            "end": {"line": index,
                                    "character": len(line_text)},
                        },
                        "selectionRange": {
                            "start": {"line": index,
                                      "character": match.start()},
                            "end": {"line": index,
                                    "character": match.end()},
                        },
                    })
                    break
        return symbols


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="soul", description="Soul, a language for AI agents")
    parser.add_argument("--version", action="version",
                        version=f"soul {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="run a .soul program")
    run_p.add_argument("file")
    run_p.add_argument("--approve-all", action="store_true",
                       help="grant every approve block without asking")
    run_p.add_argument("--memory", help="JSON file to load and save "
                                        "remember/recall memory")
    run_p.add_argument("--trace", action="store_true",
                       help="print the structured trace to stderr")
    run_p.add_argument("--json-errors", action="store_true",
                       help="print errors as JSON for agent repair")

    check_p = sub.add_parser("check", help="parse and verify "
                                           "capabilities without running")
    check_p.add_argument("file")
    check_p.add_argument("--json-errors", action="store_true")

    compile_p = sub.add_parser(
        "compile", help="compile a .soul program to Python")
    compile_p.add_argument("file")
    compile_p.add_argument("-o", "--output",
                           help="write Python here instead of "
                                "standard output")
    compile_p.add_argument("--no-check", action="store_true",
                           help="skip the capability audit "
                                "(not recommended)")

    sub.add_parser("lsp", help="run the Soul language server "
                               "over stdio")

    args = parser.parse_args(argv)
    if args.command == "lsp":
        return SoulLanguageServer().serve(sys.stdin.buffer,
                                          sys.stdout.buffer)
    source = Path(args.file).read_text(encoding="utf-8")

    if args.command == "compile":
        try:
            python_source = compile_source(
                source, check=not args.no_check)
        except SoulError as err:
            for problem in getattr(err, "problems", [err.to_dict()]):
                print(SoulError(problem["error"],
                                problem["message"],
                                problem["line"],
                                problem["hint"]),
                      file=sys.stderr)
            return 1
        if args.output:
            Path(args.output).write_text(python_source,
                                         encoding="utf-8")
            print(f"compiled {args.file} to {args.output}")
        else:
            print(python_source, end="")
        return 0

    if args.command == "check":
        try:
            problems = check_source(source)
        except SoulError as err:
            problems = [err.to_dict()]
        if problems:
            for problem in problems:
                if args.json_errors:
                    print(json.dumps(problem))
                else:
                    print(SoulError(problem["error"], problem["message"],
                                    problem["line"], problem["hint"]))
            return 1
        print("ok: program parses and every tool call is granted")
        return 0

    memory = {}
    if args.memory and Path(args.memory).exists():
        memory = revive_value(
            json.loads(Path(args.memory).read_text(encoding="utf-8")))

    approve = (lambda _: True) if args.approve_all else None
    runtime = SoulRuntime(memory=memory, approve=approve)
    try:
        runtime.run(source)
    except SoulError as err:
        if args.json_errors:
            print(json.dumps(err.to_dict()), file=sys.stderr)
        else:
            print(str(err), file=sys.stderr)
        return 1
    finally:
        if args.trace:
            for event in runtime.trace:
                print(json.dumps(event), file=sys.stderr)
        if args.memory:
            Path(args.memory).write_text(
                json.dumps(_plain(runtime.memory), indent=2),
                encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
