"""MathML to Office Math (OMML): formulas in Word exports as real, editable equations.

Covers what latex2mathml produces for analysis answers: identifiers, numbers, operators,
text, sub/superscripts, fractions, roots, accents (hat, bar), limits, n-ary operators
(sums, products, integrals) and matrices. Anything unrecognised keeps its children, so
content is never lost.
"""

from collections.abc import Iterable

from docx.oxml.ns import qn
from lxml import etree

from app.services.export_math import MATHML_NS, safe_mathml

_NARY = frozenset("∑∏∐∫∬∭∮⋃⋂⋁⋀")  # noqa: RUF001  (math symbols)
_ACCENTS = frozenset("^ˆ¯‾~˜˙¨→⃗")  # noqa: RUF001  (math symbols)


def _m(tag: str, parent: etree._Element | None = None) -> etree._Element:
    element = etree.Element(qn(f"m:{tag}"))
    if parent is not None:
        parent.append(element)
    return element


def _prop(parent: etree._Element, tag: str, value: str) -> None:
    _m(tag, parent).set(qn("m:val"), value)


def _local(element: etree._Element) -> str:
    return str(etree.QName(element).localname)


def _run(text: str, *, plain: bool = False) -> etree._Element:
    run = _m("r")
    if plain:
        _m("nor", _m("rPr", run))
    t = _m("t", run)
    t.text = text
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    return run


def _slot(tag: str, children: Iterable[etree._Element]) -> etree._Element:
    slot = _m(tag)
    for child in children:
        slot.extend(_convert(child))
    return slot


def _text(element: etree._Element) -> str:
    return "".join(element.itertext()).strip()


def _nary(char: str, sub: etree._Element | None, sup: etree._Element | None) -> etree._Element:
    nary = _m("nary")
    props = _m("naryPr", nary)
    _prop(props, "chr", char)
    if sub is None:
        _prop(props, "subHide", "1")
    if sup is None:
        _prop(props, "supHide", "1")
    nary.append(_slot("sub", [sub] if sub is not None else []))
    nary.append(_slot("sup", [sup] if sup is not None else []))
    _m("e", nary)
    return nary


def _convert(element: etree._Element) -> list[etree._Element]:
    """OMML for one MathML element."""
    tag = _local(element)
    kids = [c for c in element if isinstance(c.tag, str)]
    if tag in ("mi", "mn", "mo"):
        return [_run(_text(element))]
    if tag == "mtext":
        return [_run(_text(element), plain=True)]
    if tag == "mspace":
        return [_run(" ")]
    if tag == "mphantom":
        return []
    if tag in ("msup", "msub", "msubsup") and kids:
        base = kids[0]
        if _local(base) == "mo" and _text(base) in _NARY:
            sub = kids[1] if tag in ("msub", "msubsup") and len(kids) > 1 else None
            sup = kids[-1] if tag in ("msup", "msubsup") and len(kids) > 1 else None
            return [_nary(_text(base), sub, sup)]
        name = {"msup": "sSup", "msub": "sSub", "msubsup": "sSubSup"}[tag]
        node = _m(name)
        node.append(_slot("e", [base]))
        if tag == "msup":
            node.append(_slot("sup", kids[1:2]))
        elif tag == "msub":
            node.append(_slot("sub", kids[1:2]))
        else:
            node.append(_slot("sub", kids[1:2]))
            node.append(_slot("sup", kids[2:3]))
        return [node]
    if tag == "mfrac" and len(kids) == 2:
        fraction = _m("f")
        if element.get("linethickness") in ("0", "0px", "0pt"):
            _prop(_m("fPr", fraction), "type", "noBar")
        fraction.append(_slot("num", kids[:1]))
        fraction.append(_slot("den", kids[1:]))
        return [fraction]
    if tag in ("msqrt", "mroot"):
        radical = _m("rad")
        if tag == "msqrt":
            _prop(_m("radPr", radical), "degHide", "1")
            _m("deg", radical)
            radical.append(_slot("e", kids))
        else:
            radical.append(_slot("deg", kids[1:2]))
            radical.append(_slot("e", kids[:1]))
        return [radical]
    if tag in ("mover", "munder", "munderover") and kids:
        base = kids[0]
        if _local(base) == "mo" and _text(base) in _NARY:
            sub = kids[1] if tag in ("munder", "munderover") and len(kids) > 1 else None
            sup = kids[-1] if tag in ("mover", "munderover") and len(kids) > 1 else None
            return [_nary(_text(base), sub, sup)]
        if tag == "mover" and len(kids) == 2 and _text(kids[1]) in _ACCENTS:
            accent = _m("acc")
            _prop(_m("accPr", accent), "chr", _text(kids[1]))
            accent.append(_slot("e", [base]))
            return [accent]
        node = _slot("e", [base])
        if tag in ("munder", "munderover") and len(kids) > 1:
            low = _m("limLow")
            low.append(node)
            low.append(_slot("lim", kids[1:2]))
            node = _wrap_e(low)
        if tag in ("mover", "munderover") and len(kids) > 1:
            upp = _m("limUpp")
            upp.append(node)
            upp.append(_slot("lim", kids[-1:]))
            node = _wrap_e(upp)
        return list(node)
    if tag == "mtable":
        matrix = _m("m")
        for row in kids:
            mr = _m("mr", matrix)
            for cell in (c for c in row if isinstance(c.tag, str)):
                mr.append(_slot("e", [c for c in cell if isinstance(c.tag, str)]))
        return [matrix]
    # mrow, mstyle, mpadded, menclose, math and anything else: the children in order.
    out: list[etree._Element] = []
    for child in kids:
        out.extend(_convert(child))
    return out


def _wrap_e(node: etree._Element) -> etree._Element:
    wrapper = _m("e")
    wrapper.append(node)
    return wrapper


def omml(latex: str, display: bool) -> etree._Element | None:
    """An ``m:oMath`` (inline) or ``m:oMathPara`` (display) element, or None."""
    mathml = safe_mathml(latex, display)
    if mathml is None or etree.QName(mathml).namespace != MATHML_NS:
        return None
    math = _m("oMath")
    math.extend(_convert(mathml))
    if not display:
        return math
    paragraph = _m("oMathPara")
    paragraph.append(math)
    return paragraph
