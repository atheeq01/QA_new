"""Render trusted local templates with escaped text and pre-rendered HTML fragments."""

from functools import lru_cache
from pathlib import Path

SRC = Path(__file__).resolve().parent / "src"


@lru_cache
def _read(relative: str) -> str:
    return (SRC / relative).read_text(encoding="utf-8")


def component(name: str, **fields) -> str:
    return _read(f"components/{name}.html").format(**fields)


def render_page(name: str, **fields) -> str:
    """Embed styles so copied reports and evidence archives work offline."""
    return _read(f"pages/{name}.html").format(
        styles=_read(f"styles/{name}.css"), **fields
    )
