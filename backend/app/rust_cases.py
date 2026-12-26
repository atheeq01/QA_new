"""Render data-only cases as Rust integration tests for a qa_target library."""

import re

_CASE_ID = re.compile(r"[A-Za-z0-9_]{1,80}")
_SEGMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# fmt: off
_KEYWORDS = {
    "_", "as", "break", "const", "continue", "crate", "else", "enum",
    "extern", "false", "fn", "for", "if", "impl", "in", "let",
    "loop", "match", "mod", "move", "mut", "pub", "ref", "return",
    "self", "Self", "static", "struct", "super", "trait", "true", "type",
    "unsafe", "use", "where", "while", "async", "await", "dyn", "abstract",
    "become", "box", "do", "final", "gen", "macro", "override", "priv",
    "try", "typeof", "unsized", "virtual", "yield", "union", "raw", "safe",
    "macro_rules",
}
# fmt: on
_FIELDS = {"id", "command", "args", "expected"}
_ESCAPES = {'"': r"\"", "\\": r"\\", "\n": r"\n", "\r": r"\r", "\t": r"\t"}


def _literal(value: object) -> str:
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) is int and -(2**63) <= value < 2**63:
        return str(value)
    if type(value) is str:
        chars = []
        for char in value:
            if 0xD800 <= ord(char) <= 0xDFFF:
                raise ValueError("Strings must contain only Unicode scalar values")
            if char in _ESCAPES:
                chars.append(_ESCAPES[char])
            elif " " <= char <= "~":
                chars.append(char)
            else:
                chars.append(f"\\u{{{ord(char):x}}}")
        return 'String::from("' + "".join(chars) + '")'
    raise ValueError("Expected a boolean, signed 64-bit integer or string")


def render(cases: list[dict]) -> str:
    """Render each synchronous call once in input order. Null expected means unit."""
    if type(cases) is not list or not cases:
        raise ValueError("Provide a nonempty list of Rust cases")
    seen = set()
    tests = []
    for case in cases:
        if type(case) is not dict or case.keys() != _FIELDS:
            raise ValueError(
                "Each case must contain exactly id, command, args and expected"
            )
        case_id = case["id"]
        if (
            type(case_id) is not str
            or not _CASE_ID.fullmatch(case_id)
            or case_id in _KEYWORDS
        ):
            raise ValueError("Invalid Rust case ID")
        if case_id in seen:
            raise ValueError("Duplicate Rust case ID")
        seen.add(case_id)
        command = case["command"]
        if type(command) is not str or any(
            not _SEGMENT.fullmatch(part) or part in _KEYWORDS
            for part in command.split("::")
        ):
            raise ValueError("Invalid relative Rust command path")
        if type(case["args"]) is not list:
            raise ValueError("Rust arguments must be a list")
        args = ", ".join(_literal(value) for value in case["args"])
        expected = "()" if case["expected"] is None else _literal(case["expected"])
        tests.append(
            f"#[test]\nfn qa_{case_id}() {{\n"
            f"    assert_eq!(::qa_target::{command}({args}), {expected});\n"
            "}\n"
        )
    return "\n".join(tests)
