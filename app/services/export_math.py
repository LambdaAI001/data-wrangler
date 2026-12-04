"""Math in exported answers: the same rules as the chat (web/src/lib/math.ts).

Answers write formulas as ``$$…$$``, ``\\(…\\)``, ``\\[…\\]`` or LaTeX-looking ``$…$``; a
plain dollar stays a currency sign. Before markdown parsing each formula is swapped for a
placeholder, so markdown never mangles LaTeX; the renderers put MathML (HTML) or a native
Word equation (docx) in its place. Shared test cases: web/src/lib/math-cases.json.
"""

import html
import re
from collections.abc import Callable
from dataclasses import dataclass

from latex2mathml.converter import convert
from lxml import etree

_FENCE = re.compile(r"^( {0,3})(`{3,}|~{3,})")
_COMMAND = re.compile(r"\\[A-Za-z]+")
_SCRIPT = re.compile(r"[\^_]")
_VARIABLE = re.compile(
    r"^[A-Za-z](?:_\{?\w+\}?)?(?:\s*(?:=|<|>|\\le|\\ge|≤|≥)\s*[-+\u2212]?\d[\d.,]*%?)?$"
)
_DISPLAY_BRACKETS = re.compile(r"^([ \t]*)\\\[[ \t]*\n?([\s\S]+?)\n?[ \t]*\\\][ \t]*$", re.M)
_INLINE_BRACKETS = re.compile(r"\\\[([\s\S]+?)\\\]")
_PARENS = re.compile(r"\\\(([\s\S]+?)\\\)")
_INLINE_CODE = re.compile(r"(`+[^`]*?`+)")
_DISPLAY_DOLLARS = re.compile(r"^([ \t]*)\$\$[ \t]*\n([\s\S]+?)\n[ \t]*\$\$[ \t]*$", re.M)
_INLINE_DOLLARS = re.compile(r"\$\$([^\n]+?)\$\$")

MATHML_NS = "http://www.w3.org/1998/Math/MathML"
PLACEHOLDER = re.compile("(\\d+)")


def looks_like_math(inner: str) -> bool:
    """Whether the inside of a ``$…$`` span reads as a formula rather than money or prose."""
    if len(inner) > 300 or inner[:1].isspace() or inner[-1:].isspace() or inner[:1].isdigit():
        return False
    return bool(_COMMAND.search(inner) or _SCRIPT.search(inner) or _VARIABLE.match(inner))


def _closing_dollar(text: str, start: int) -> int:
    index = start
    while index < len(text):
        char = text[index]
        if char == "\n":
            return -1
        if char == "\\":
            index += 2
            continue
        if char == "$":
            following = text[index + 1 : index + 2]
            # "$5 and $6": a dollar right before a digit opens money, it doesn't close math.
            return -1 if following == "$" or following.isdigit() else index
        index += 1
    return -1


def _single_dollars(text: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text):
            out.append(text[index : index + 2])
            index += 2
        elif char != "$":
            out.append(char)
            index += 1
        elif text[index + 1 : index + 2] == "$":  # an existing $$…$$: copy it whole
            end = text.find("$$", index + 2)
            stop = len(text) if end == -1 else end + 2
            out.append(text[index:stop])
            index = stop
        else:
            close = _closing_dollar(text, index + 1)
            if close != -1 and looks_like_math(text[index + 1 : close]):
                out.append(f"$${text[index + 1 : close]}$$")
                index = close + 1
            else:
                out.append(char)
                index += 1
    return "".join(out)


def _prose(text: str) -> str:
    text = _DISPLAY_BRACKETS.sub(lambda m: f"{m[1]}$$\n{m[1]}{m[2].strip()}\n{m[1]}$$", text)
    text = _INLINE_BRACKETS.sub(lambda m: f"$${m[1].strip()}$$", text)
    text = _PARENS.sub(lambda m: f"$${m[1].strip()}$$", text)
    return _single_dollars(text)


def _map_prose(markdown: str, rewrite: Callable[[str], str]) -> str:
    """Apply ``rewrite`` to the prose only: fenced code blocks and inline code are kept."""
    out: list[str] = []
    prose: list[str] = []
    fence: str | None = None

    def flush() -> None:
        if prose:
            parts = _INLINE_CODE.split("\n".join(prose))
            out.append("".join(p if i % 2 else rewrite(p) for i, p in enumerate(parts)))
            prose.clear()

    for line in markdown.split("\n"):
        match = _FENCE.match(line)
        if fence is None and match:
            flush()
            fence = match[2]
            out.append(line)
        elif fence is not None:
            out.append(line)
            if line.strip().startswith(fence):
                fence = None
        else:
            prose.append(line)
    flush()
    return "\n".join(out)


def normalize_math(markdown: str) -> str:
    """Every formula in ``$$…$$`` form; code and money untouched."""
    if "$" not in markdown and "\\" not in markdown:
        return markdown
    return _map_prose(markdown, _prose)


@dataclass(frozen=True, slots=True)
class Formula:
    latex: str
    display: bool


def extract_math(markdown: str) -> tuple[str, list[Formula]]:
    """The markdown with each formula (outside code) replaced by a placeholder."""
    formulas: list[Formula] = []

    def hold(latex: str, display: bool) -> str:
        formulas.append(Formula(latex.strip(), display))
        return f"{len(formulas) - 1}"

    def swap(text: str) -> str:
        text = _DISPLAY_DOLLARS.sub(lambda m: f"{m[1]}{hold(m[2], True)}", text)
        return _INLINE_DOLLARS.sub(lambda m: hold(m[1], False), text)

    return _map_prose(normalize_math(markdown), swap), formulas


# MathML kept in exports. Anything else (links, event handlers, styles) is dropped: the
# LaTeX is model-written, and latex2mathml turns \href into an href attribute.
_ELEMENTS = frozenset(
    [
        "math",
        "mrow",
        "mi",
        "mn",
        "mo",
        "mtext",
        "mspace",
        "msup",
        "msub",
        "msubsup",
        "mfrac",
        "msqrt",
        "mroot",
        "mover",
        "munder",
        "munderover",
        "mtable",
        "mtr",
        "mtd",
        "mstyle",
        "mpadded",
        "mphantom",
        "menclose",
    ]
)
_ATTRIBUTES = frozenset(
    [
        "display",
        "mathvariant",
        "accent",
        "accentunder",
        "stretchy",
        "fence",
        "separator",
        "lspace",
        "rspace",
        "linethickness",
        "columnalign",
        "rowalign",
        "displaystyle",
        "scriptlevel",
        "width",
        "notation",
    ]
)


def safe_mathml(latex: str, display: bool) -> etree._Element | None:
    """The formula as allowlisted MathML, or None when it cannot be converted."""
    try:
        root = etree.fromstring(convert(latex, display="block" if display else "inline"))
    except Exception:  # noqa: BLE001  (the caller shows the LaTeX source instead)
        return None
    for element in list(root.iter()):
        name = etree.QName(element)
        if name.namespace != MATHML_NS or name.localname not in _ELEMENTS:
            parent = element.getparent()
            if parent is not None:
                parent.remove(element)
            continue
        for attribute in list(element.attrib):
            if attribute.startswith("{") or attribute not in _ATTRIBUTES:
                del element.attrib[attribute]
    return root


def mathml_html(formula: Formula) -> str:
    """The formula for the HTML export: MathML, or its LaTeX as code if unconvertible."""
    element = safe_mathml(formula.latex, formula.display)
    if element is None:
        return f"<code>{html.escape(formula.latex)}</code>"
    return str(etree.tostring(element, encoding="unicode"))
