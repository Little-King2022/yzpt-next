"""OpenUI Lang 0.5 parsing, validation and serialization for the trusted component library (D-69).

A focused port of ``@openuidev/lang-core`` 0.4 (the version ``@openuidev/vue-lang`` renders):
same tokens, fences, comments, statements and positional arguments. The browser parser stays
permissive and drops broken pieces; the server is strict so the model gets one precise repair
list before anything is published. Features the prompt does not teach (``Query``, ``Mutation``,
``$variables``, operators and data built-ins) are rejected. The library itself is read from
``resources/openui/library.json``, generated from the same schema module the renderer uses.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .skills import resource_root

MAX_BYTES = 96 * 1024
MAX_STATEMENTS = 400
MAX_NODES = 2000
ACTION_STEPS = {"ToAssistant", "OpenUrl"}
IMAGE_SOURCE = re.compile(r"^(attachment|artifact):[A-Za-z0-9_-]{1,64}$|^data:image/(png|jpeg|webp|gif);base64,[A-Za-z0-9+/=\s]+$")


@dataclass(frozen=True)
class Library:
    root: str
    prompt: str
    defs: dict[str, dict]
    lang_core: str

    @property
    def components(self) -> dict[str, dict]:
        return {name: self.defs[name] for name in self.defs if not name.startswith("__")}


@cache
def library(path: str | None = None) -> Library:
    source = Path(path) if path else resource_root() / "openui" / "library.json"
    data = json.loads(source.read_text("utf-8"))
    return Library(root=data["root"], prompt=data["prompt"], defs=data["spec"]["schema"]["$defs"],
                   lang_core=data["langCore"])


# ---------------------------------------------------------------------------------------------
# AST
# ---------------------------------------------------------------------------------------------

_MISSING = object()


@dataclass(frozen=True)
class Ref:
    name: str


@dataclass(frozen=True)
class Call:
    name: str
    args: tuple
    builtin: bool = False  # ``@Name(...)``


@dataclass
class Issue:
    code: str
    message: str
    statement: str | None = None
    component: str | None = None
    path: str = ""

    def as_dict(self) -> dict:
        return {key: value for key, value in self.__dict__.items() if value not in (None, "")}

    def __str__(self) -> str:
        where = ".".join(item for item in (self.statement, self.path) if item)
        return f"{where}: {self.message}" if where else self.message


class OpenUiInvalid(ValueError):
    def __init__(self, issues: list[Issue]):
        self.issues = issues
        super().__init__("; ".join(str(issue) for issue in issues[:6]))


@dataclass
class Program:
    source: str
    statements: dict[str, Any]
    root: Call
    actions: list[str] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------------------------
# Text preprocessing (mirrors lang-core stripFences / stripComments)
# ---------------------------------------------------------------------------------------------

def _skip_string(text: str, start: int) -> int:
    if text[start] != '"':
        return start
    index = start + 1
    while index < len(text):
        if text[index] == "\\":
            index += 2
        elif text[index] == '"':
            return index + 1
        else:
            index += 1
    return index


def strip_fences(text: str) -> str:
    blocks, index = [], 0
    while index < len(text):
        start = -1
        while index < len(text):
            after = _skip_string(text, index)
            if after > index:
                index = after
                continue
            if text.startswith("```", index):
                start = index
                break
            index += 1
        if start < 0:
            break
        body = text.find("\n", start + 3)
        if body < 0:
            blocks.append("")
            break
        cursor, close = body + 1, -1
        while cursor < len(text):
            after = _skip_string(text, cursor)
            if after > cursor:
                cursor = after
                continue
            if text.startswith("```", cursor):
                close = cursor
                break
            cursor += 1
        blocks.append(text[body + 1:close if close >= 0 else len(text)])
        index = close + 3 if close >= 0 else len(text)
    return "\n".join(blocks) if blocks else text


def strip_comments(text: str) -> str:
    quote: str | None = None
    lines = []
    for line in text.split("\n"):
        index, cut = 0, len(line)
        while index < len(line):
            char = line[index]
            if quote:
                if char == "\\":
                    index += 2
                    continue
                if char == quote:
                    quote = None
            elif char in "\"'":
                quote = char
            elif char == "#" or line.startswith("//", index):
                cut = index
                break
            index += 1
        lines.append(line[:cut].rstrip() if cut < len(line) else line)
    return "\n".join(lines)


def preprocess(text: str) -> str:
    return strip_comments(strip_fences(text.strip())).strip()


# ---------------------------------------------------------------------------------------------
# Tokens and statements
# ---------------------------------------------------------------------------------------------

NEWLINE, PUNCT, STRING, NUMBER, IDENT, TYPE, STATE, BUILTIN, LITERAL, OPERATOR, END = (
    "newline", "punct", "string", "number", "ident", "type", "state", "builtin", "literal", "operator", "end")
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")
_VALUE_END = {STRING, NUMBER, IDENT, TYPE, STATE, LITERAL}


@dataclass(frozen=True)
class Token:
    kind: str
    value: Any = None
    line: int = 0


def tokenize(text: str) -> list[Token]:
    tokens: list[Token] = []
    index, line = 0, 1
    while index < len(text):
        char = text[index]
        if char in " \t\r":
            index += 1
        elif char == "\n":
            tokens.append(Token(NEWLINE, line=line))
            line += 1
            index += 1
        elif char in "()[]{},:":
            tokens.append(Token(PUNCT, char, line))
            index += 1
        elif char == "=" and not text.startswith("==", index):
            tokens.append(Token(PUNCT, "=", line))
            index += 1
        elif char == '"':
            end = _skip_string(text, index)
            raw = text[index:end]
            try:
                value = json.loads(raw if raw.endswith('"') and len(raw) > 1 else raw + '"')
            except ValueError:
                value = raw.strip('"')
            tokens.append(Token(STRING, value, line))
            line += raw.count("\n")
            index = end
        elif char == "'":
            index += 1
            value = []
            escapes = {"n": "\n", "t": "\t"}
            while index < len(text) and text[index] != "'":
                if text[index] == "\\" and index + 1 < len(text):
                    value.append(escapes.get(text[index + 1], text[index + 1]))
                    index += 2
                else:
                    value.append(text[index])
                    index += 1
            index += 1
            tokens.append(Token(STRING, "".join(value), line))
        elif (number := _NUMBER.match(text, index)) and (
                char != "-" or not tokens or tokens[-1].kind not in _VALUE_END
                and tokens[-1].value not in (")", "]")):
            raw = number.group()
            tokens.append(Token(NUMBER, float(raw) if any(c in raw for c in ".eE") else int(raw), line))
            index = number.end()
        elif char in "$@" and (word := _WORD.match(text, index + 1)):
            tokens.append(Token(STATE if char == "$" else BUILTIN, word.group(), line))
            index = word.end()
        elif word := _WORD.match(text, index):
            value = word.group()
            if value in ("true", "false", "null"):
                tokens.append(Token(LITERAL, {"true": True, "false": False, "null": None}[value], line))
            else:
                tokens.append(Token(TYPE if value[0].isupper() else IDENT, value, line))
            index = word.end()
        else:
            operator = next((op for op in ("==", "!=", ">=", "<=", "&&", "||") if text.startswith(op, index)), char)
            tokens.append(Token(OPERATOR, operator, line))
            index += len(operator)
    tokens.append(Token(END, line=line))
    return tokens


def split_statements(tokens: list[Token]) -> tuple[list[tuple[str, Token, list[Token]]], list[Issue]]:
    statements, issues, position = [], [], 0
    while position < len(tokens) and tokens[position].kind != END:
        if tokens[position].kind == NEWLINE:
            position += 1
            continue
        head = tokens[position]
        if head.kind in (IDENT, TYPE, STATE) and tokens[position + 1].kind == PUNCT and tokens[position + 1].value == "=":
            position += 2
            body, depth = [], 0
            while tokens[position].kind != END and not (tokens[position].kind == NEWLINE and depth <= 0):
                token = tokens[position]
                if token.kind == PUNCT and token.value in "([{":
                    depth += 1
                elif token.kind == PUNCT and token.value in ")]}":
                    depth -= 1
                if token.kind != NEWLINE:
                    body.append(token)
                position += 1
            statements.append((head.value, head, body))
        else:
            issues.append(Issue("parse-failed", f"line {head.line} is not a statement `name = Expression`"))
            while tokens[position].kind not in (NEWLINE, END):
                position += 1
    return statements, issues


class _Parser:
    def __init__(self, tokens: list[Token], statement: str):
        self.tokens, self.index, self.statement = tokens, 0, statement

    def fail(self, message: str, code: str = "parse-failed") -> OpenUiInvalid:
        return OpenUiInvalid([Issue(code, message, self.statement)])

    def peek(self) -> Token:
        return self.tokens[self.index] if self.index < len(self.tokens) else Token(END)

    def take(self) -> Token:
        token = self.peek()
        self.index += 1
        return token

    def expect(self, value: str) -> None:
        token = self.take()
        if token.kind != PUNCT or token.value != value:
            raise self.fail(f"expected `{value}` but found {token.value or token.kind!s}")

    def parse(self) -> Any:
        value = self.value()
        token = self.peek()
        if token.kind != END:
            if token.kind == OPERATOR:
                raise self.fail(f"operator `{token.value}` is unavailable; write literal values")
            raise self.fail(f"unexpected {token.value or token.kind!s} after the expression; "
                            "arguments are positional and commas separate them")
        return value

    def sequence(self, close: str) -> list:
        items = []
        while not (self.peek().kind == PUNCT and self.peek().value == close):
            if self.peek().kind == END:
                raise self.fail(f"missing `{close}`")
            if self.peek().kind == PUNCT and self.peek().value == ",":
                self.take()
                continue
            if self.peek().kind in (IDENT, TYPE) and self.index + 1 < len(self.tokens) and \
                    self.tokens[self.index + 1].kind == PUNCT and self.tokens[self.index + 1].value in (":", "="):
                sep = self.tokens[self.index + 1].value
                raise self.fail(f"named argument `{self.peek().value}{sep}` is not supported; arguments are positional")
            items.append(self.value())
        self.take()
        return items

    def value(self) -> Any:
        token = self.take()
        if token.kind in (STRING, NUMBER, LITERAL):
            return token.value
        if token.kind == PUNCT and token.value == "[":
            return self.sequence("]")
        if token.kind == PUNCT and token.value == "{":
            result = {}
            while not (self.peek().kind == PUNCT and self.peek().value == "}"):
                key = self.take()
                if key.kind == PUNCT and key.value == ",":
                    continue
                if key.kind not in (IDENT, TYPE, STRING):
                    raise self.fail("object keys must be names or strings")
                self.expect(":")
                result[str(key.value)] = self.value()
            self.take()
            return result
        if token.kind in (TYPE, IDENT, BUILTIN):
            if self.peek().kind == PUNCT and self.peek().value == "(":
                self.take()
                if token.kind == IDENT:
                    raise self.fail(f"`{token.value}(...)` is not a component; component names start with a capital letter",
                                    "unknown-component")
                if token.value in ("Query", "Mutation"):
                    raise self.fail(f"{token.value} is unavailable; pass values from your tool results", "inline-reserved")
                return Call(token.value, tuple(self.sequence(")")), token.kind == BUILTIN)
            if token.kind == BUILTIN:
                raise self.fail(f"@{token.value} must be called")
            return Ref(token.value)
        if token.kind == STATE:
            raise self.fail(f"${token.value}: $variables are unavailable")
        if token.kind == OPERATOR:
            raise self.fail(f"operator `{token.value}` is unavailable; write literal values")
        raise self.fail("an expression is missing")


# ---------------------------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------------------------

def _public_url(value: Any) -> bool:
    if not isinstance(value, str) or len(value) > 2048:
        return False
    url = urlsplit(value)
    return url.scheme in ("http", "https") and bool(url.hostname) and url.username is None


class _Validator:
    def __init__(self, lib: Library, statements: dict[str, Any]):
        self.lib, self.statements = lib, statements
        self.issues: list[Issue] = []
        self.reached: set[str] = set()
        self.actions: list[str] = []
        self.nodes = 0

    def issue(self, code: str, message: str, statement: str, component: str | None = None, path: str = "") -> None:
        self.issues.append(Issue(code, message, statement, component, path))

    def resolve(self, value: Any, statement: str, stack: tuple[str, ...]) -> tuple[Any, str, tuple[str, ...]]:
        while isinstance(value, Ref):
            if value.name in stack:
                self.issue("cycle", f"`{value.name}` refers to itself", statement)
                return _MISSING, statement, stack
            if value.name not in self.statements:
                self.issue("unresolved", f"`{value.name}` is referenced but never defined", statement)
                return _MISSING, statement, stack
            self.reached.add(value.name)
            stack = (*stack, value.name)
            statement, value = value.name, self.statements[value.name]
        return value, statement, stack

    def check(self, value: Any, schema: dict, statement: str, component: str, path: str,
              stack: tuple[str, ...]) -> bool:
        value, target, stack = self.resolve(value, statement, stack)
        if value is _MISSING:
            return False
        if target != statement:
            statement, path = target, ""
        if "$ref" in schema:
            name = schema["$ref"].rsplit("/", 1)[-1]
            if name in self.lib.components:
                return self.component(value, name, statement, path, stack)
            return self.check(value, self.lib.defs[name], statement, component, path, stack)
        if "anyOf" in schema:
            options = schema["anyOf"]
            names = [item["$ref"].rsplit("/", 1)[-1] for item in options if "$ref" in item]
            if isinstance(value, Call) and not value.builtin and names:
                if value.name in names:
                    return self.component(value, value.name, statement, path, stack)
                self.issue("type-mismatch", f"{value.name} is not allowed here; use {' | '.join(names)}",
                           statement, component, path)
                return False
            for option in options:
                probe = _Validator(self.lib, self.statements)
                if probe.check(value, option, statement, component, path, stack) and not probe.issues:
                    return self.check(value, option, statement, component, path, stack)
            self.issue("type-mismatch", f"value {self.describe(value)} has the wrong type", statement, component, path)
            return False
        if not schema:  # any: only action expressions use it
            return True
        if isinstance(value, Call):
            self.issue("type-mismatch", f"{self.describe(value)} cannot be used where a value is expected",
                       statement, component, path)
            return False
        types = schema.get("type")
        types = types if isinstance(types, list) else [types] if types else []
        kind = _json_type(value)
        if types and kind not in types and not (kind == "integer" and "number" in types):
            self.issue("type-mismatch", f"expected {' | '.join(types)}, got {self.describe(value)}",
                       statement, component, path)
            return False
        if "enum" in schema and value not in schema["enum"]:
            self.issue("type-mismatch", f"{value!r} must be one of {schema['enum']}", statement, component, path)
            return False
        if kind == "array" and "items" in schema:
            return all([self.check(item, schema["items"], statement, component, f"{path}[{index}]", stack)
                        for index, item in enumerate(value)])
        return True

    @staticmethod
    def describe(value: Any) -> str:
        if isinstance(value, Call):
            return ("@" if value.builtin else "") + value.name + "(...)"
        return json.dumps(value, ensure_ascii=False)[:60]

    def component(self, value: Any, expected: str | None, statement: str, path: str,
                  stack: tuple[str, ...]) -> bool:
        if not isinstance(value, Call) or value.builtin:
            self.issue("type-mismatch", f"expected a {expected or 'component'} call, got {self.describe(value)}",
                       statement, expected, path)
            return False
        name = value.name
        if name not in self.lib.components:
            self.issue("unknown-component", f"{name} is not in the component library", statement, name, path)
            return False
        if expected and name != expected:
            self.issue("type-mismatch", f"expected {expected}, got {name}", statement, name, path)
            return False
        self.nodes += 1
        if self.nodes > MAX_NODES:
            self.issue("too-large", f"more than {MAX_NODES} components; summarise or paginate", statement)
            return False
        definition = self.lib.defs[name]
        props = list(definition.get("properties", {}))
        required = set(definition.get("required", []))
        ok = True
        if len(value.args) > len(props):
            self.issue("excess-args", f"{name} takes at most {len(props)} arguments ({', '.join(props)})",
                       statement, name, path)
            ok = False
        args = dict(zip(props, value.args))
        for prop in props:
            where = f"{path}.{prop}" if path else prop
            if prop not in args or args[prop] is None:
                if prop in required:
                    self.issue("missing-required" if prop not in args else "null-required",
                               f"{name} requires {prop} (signature {name}({', '.join(props)}))", statement, name, where)
                    ok = False
                continue
            if name == "Button" and prop == "action":
                ok = self.action(args[prop], statement, where, stack) and ok
            else:
                ok = self.check(args[prop], definition["properties"][prop], statement, name, where, stack) and ok
        if ok:
            ok = self.semantics(name, args, statement, path, stack)
        return ok

    def literal(self, value: Any, statement: str, stack: tuple[str, ...]) -> Any:
        value, _, _ = self.resolve(value, statement, stack)
        if isinstance(value, list):
            return [self.literal(item, statement, stack) for item in value]
        return value

    def action(self, value: Any, statement: str, path: str, stack: tuple[str, ...]) -> bool:
        value, statement, stack = self.resolve(value, statement, stack)
        if value is _MISSING:
            return False
        steps = value.args[0] if isinstance(value, Call) and value.name == "Action" and not value.builtin \
            and len(value.args) == 1 else [value]
        steps = self.literal(steps, statement, stack)
        if not isinstance(steps, list) or not steps:
            self.issue("invalid-action", "Action needs a list of @ToAssistant / @OpenUrl steps", statement, "Button", path)
            return False
        for step in steps:
            step = self.literal(step, statement, stack)
            if not isinstance(step, Call) or not step.builtin or step.name not in ACTION_STEPS:
                self.issue("invalid-action", f"{self.describe(step)} is not an available action step; "
                           "use @ToAssistant(\"message\") or @OpenUrl(\"https://...\")", statement, "Button", path)
                return False
            args = [self.literal(item, statement, stack) for item in step.args]
            if step.name == "ToAssistant":
                if not args or not isinstance(args[0], str) or not args[0].strip() or len(args[0]) > 2000 \
                        or len(args) > 2 or (len(args) == 2 and not isinstance(args[1], str)):
                    self.issue("invalid-action", "@ToAssistant(message, context?) takes a message string and an "
                               "optional context string", statement, "Button", path)
                    return False
                self.actions.append(args[0])
            elif len(args) != 1 or not _public_url(args[0]):
                self.issue("invalid-action", "@OpenUrl needs one public http(s) URL", statement, "Button", path)
                return False
        return True

    def semantics(self, name: str, args: dict, statement: str, path: str, stack: tuple[str, ...]) -> bool:
        value = lambda key: self.literal(args.get(key), statement, stack)  # noqa: E731
        if name == "Button" and args.get("action") is None:
            label = value("label")
            if label:
                self.actions.append(label)
        elif name == "Image" and not IMAGE_SOURCE.match(str(value("src"))):
            self.issue("invalid-media", "Image src must be attachment:<id>, artifact:<id> or a data:image URI",
                       statement, name, path)
            return False
        elif name == "Table":
            width = len(value("columns"))
            for index, row in enumerate(value("rows")):
                if len(row) != width:
                    self.issue("type-mismatch", f"row {index} has {len(row)} cells for {width} columns; "
                               "use null for unknown cells", statement, name, f"{path}.rows[{index}]".lstrip("."))
                    return False
        elif name == "BarChart" and len(value("labels")) != len(value("values")):
            self.issue("type-mismatch", "labels and values must have the same length", statement, name, path)
            return False
        return True


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "call"


def parse_program(source: Any, lib: Library | None = None) -> Program:
    """Parse and validate a complete program. Raises ``OpenUiInvalid`` with every issue found."""
    lib = lib or library()
    if not isinstance(source, str) or not source.strip():
        raise OpenUiInvalid([Issue("parse-failed", "program must be non-empty openui-lang text")])
    if len(source.encode("utf-8")) > MAX_BYTES:
        raise OpenUiInvalid([Issue("too-large", "program is too large; summarise or paginate the data")])
    text = preprocess(source)
    raw, issues = split_statements(tokenize(text))
    if len(raw) > MAX_STATEMENTS:
        raise OpenUiInvalid([Issue("too-large", f"more than {MAX_STATEMENTS} statements")])
    statements: dict[str, Any] = {}
    for name, head, body in raw:
        if head.kind == STATE:
            issues.append(Issue("parse-failed", "$variables are unavailable", "$" + name))
            continue
        try:
            statements[name] = _Parser(body, name).parse()
        except OpenUiInvalid as error:
            issues += error.issues
    if issues:
        raise OpenUiInvalid(issues)
    if "root" not in statements:
        raise OpenUiInvalid([Issue("no-root", f"define `root = {lib.root}(...)` as the first statement")])
    validator = _Validator(lib, statements)
    validator.reached.add("root")
    root, _, _ = validator.resolve(statements["root"], "root", ("root",))
    validator.component(root, None, "root", "", ("root",))
    if validator.issues:
        raise OpenUiInvalid(validator.issues)
    orphans = [name for name in statements if name not in validator.reached]
    return Program(source=text, statements=statements, root=root, actions=list(dict.fromkeys(validator.actions)),
                   orphans=orphans)


# ---------------------------------------------------------------------------------------------
# Serialization (server-built programs)
# ---------------------------------------------------------------------------------------------

def literal(value: Any) -> str:
    """OpenUI Lang literal for JSON-like data; strings use JSON escapes, which the tokenizer reads."""
    if isinstance(value, Expr):
        return value.text
    if value is None or isinstance(value, bool):
        return {None: "null", True: "true", False: "false"}[value]
    if isinstance(value, (int, float)):
        if value != value or value in (float("inf"), float("-inf")):
            return "null"
        return json.dumps(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(literal(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{json.dumps(str(key), ensure_ascii=False)}: {literal(item)}"
                               for key, item in value.items()) + "}"
    raise TypeError(f"cannot serialize {type(value).__name__}")


@dataclass(frozen=True)
class Expr:
    text: str


def call(name: str, *args: Any) -> Expr:
    """``Name(arg, ...)`` with trailing ``None`` arguments omitted and inner ones written as null."""
    values = list(args)
    while values and values[-1] is None:
        values.pop()
    return Expr(f"{name}({', '.join(literal(item) for item in values)})")


def ref(name: str) -> Expr:
    return Expr(name)


class ProgramBuilder:
    """Collect ``name = expression`` statements, root first, for streaming-friendly output."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.root: str | None = None
        self.counter = 0

    def add(self, expression: Expr, name: str | None = None) -> Expr:
        if name is None:
            self.counter += 1
            name = f"n{self.counter}"
        self.lines.append(f"{name} = {expression.text}")
        return ref(name)

    def build(self, root: Expr) -> str:
        return "\n".join([f"root = {root.text}", *self.lines])
