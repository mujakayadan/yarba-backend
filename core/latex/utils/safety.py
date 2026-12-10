"""LaTeX safety utilities for escaping special characters and sanitizing content."""

import re
from re import Pattern

from config.logging_config import get_logger

logger = get_logger(__name__)

# Dictionary of LaTeX special characters and their escaped versions
LATEX_SPECIAL_CHARS: dict[str, str] = {
    "&": "\\&",
    "%": "\\%",
    "$": "\\$",
    "#": "\\#",
    "_": "\\_",
    "{": "\\{",
    "}": "\\}",
    "~": "\\textasciitilde{}",
    "^": "\\textasciicircum{}",
    "\\": "\\textbackslash{}",
    "<": "\\textless{}",
    ">": "\\textgreater{}",
    "|": "\\textbar{}",
    '"': "\\textquotedbl{}",
    "'": "\\textquotesingle{}",
    "`": "\\textasciigrave{}",
}

LATEX_SPECIAL_CHARS_PATTERN: Pattern = re.compile(
    "|".join(map(re.escape, LATEX_SPECIAL_CHARS.keys()))
)

latex_escape_map = LATEX_SPECIAL_CHARS


def escape_latex(text: str) -> str:
    """Escape special LaTeX characters in text."""
    if not text:
        return ""

    return LATEX_SPECIAL_CHARS_PATTERN.sub(
        lambda match: LATEX_SPECIAL_CHARS[match.group()], text
    )


def sanitize_latex(text: str | None, allow_math: bool = False) -> str:
    """Sanitize text for safe use in LaTeX documents.

    This function performs the following:
    1. Handles None values
    2. Escapes special LaTeX characters
    3. Optionally preserves math mode content
    4. Removes potentially harmful commands

    Args:
        text: Text to sanitize
        allow_math: Whether to preserve math mode content

    Returns:
        str: Sanitized text safe for LaTeX
    """
    if text is None:
        return ""

    # Convert to string if not already
    text = str(text)

    if not allow_math:
        # Remove LaTeX math environments while preserving literal '$' amounts via escape_latex()
        text = re.sub(
            r"\\begin\{(equation|align|math).*?\}.*?\\end\{\1\}",
            "",
            text,
            flags=re.DOTALL,
        )

    # Remove potentially harmful commands
    harmful_commands = [
        r"\\input",
        r"\\include",
        r"\\write",
        r"\\read",
        r"\\openin",
        r"\\openout",
        r"\\catcode",
        r"\\def",
        r"\\let",
        r"\\futurelet",
        r"\\newcommand",
        r"\\renewcommand",
        r"\\newenvironment",
        r"\\renewenvironment",
    ]

    for command in harmful_commands:
        text = re.sub(f"{command}.*", "", text)

    # Escape special characters
    text = escape_latex(text)

    return text
