import pytest

from backend.app.rust_cases import render

CASE = {"id": "sum_1", "command": "math::sum", "args": [-1, 5], "expected": 4}


def test_render_order_and_scalars():
    cases = [
        CASE,
        {"id": "2", "command": "negate", "args": [True], "expected": False},
        {"id": "clear", "command": "reset", "args": [], "expected": None},
    ]
    expected = """#[test]
fn qa_sum_1() {
    assert_eq!(::qa_target::math::sum(-1, 5), 4);
}

#[test]
fn qa_2() {
    assert_eq!(::qa_target::negate(true), false);
}

#[test]
fn qa_clear() {
    assert_eq!(::qa_target::reset(), ());
}
"""
    assert render(cases) == expected
    assert render(cases) == expected


def test_string_escaping_and_integer_bounds():
    case = {
        "id": "string_test",
        "command": "convert",
        "args": ['"); panic!("x"); //\\\n\r\t\0', -(2**63), 2**63 - 1],
        "expected": "é😀",
    }
    assert (
        render([case])
        == r"""#[test]
fn qa_string_test() {
    assert_eq!(::qa_target::convert(String::from("\"); panic!(\"x\"); //\\\n\r\t\u{0}"), -9223372036854775808, 9223372036854775807), String::from("\u{e9}\u{1f600}"));
}
"""
    )


@pytest.mark.parametrize(
    "cases",
    [
        None,
        [],
        [None],
        (CASE,),
        [CASE, CASE],
        [{}],
        [dict(CASE, code="extra")],
    ],
)
def test_rejects_malformed_suite(cases):
    with pytest.raises(ValueError):
        render(cases)


@pytest.mark.parametrize(
    ("key", "values"),
    [
        ("id", ["", "_", "fn", "case\n", "foo-bar", "a(){}", 1, None]),
        (
            "command",
            [
                "",
                "_",
                "a::",
                "::run",
                "a::9",
                "crate::f",
                "Self",
                "a::gen",
                "x()",
                "bad!()",
                "a::r#fn",
                "run\n",
                "a;panic!()",
                2,
            ],
        ),
        ("args", [None, "str", (), [None], [1.0], [{}], [[]], [2**63], ["\ud800"]]),
        ("expected", [-(2**63) - 1, 2**63, 0.0, {}, [], "\udfff"]),
    ],
)
def test_rejects_invalid_case_fields(key, values):
    for value in values:
        with pytest.raises(ValueError):
            render([{**CASE, key: value}])
