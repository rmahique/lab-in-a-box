#!/usr/bin/env python3.11
"""
Compare a translated guide of docs/src/ with its English original: the same elements in the same order, with the same
attributes, and the same code. Only the text between them may differ.

Usage: docs_translations.py <english.html> <translation.html>
Prints each difference and exits 1 when there is one. 181_docs_search_metadata.sh calls differences() for every guide.
"""
import re
import sys
from pathlib import Path

_TAG = re.compile(r"<[^>]+>")
_CODE = re.compile(r"<code[^>]*>(.*?)</code>", re.DOTALL)
_PRE = re.compile(r"<pre>.*?</pre>", re.DOTALL)
_BLOCK = re.compile(r"</?(?:h[1-6]|p|ul|ol|li|table|thead|tbody|tr|th|td|blockquote|pre|hr|figure|aside)\b[^>]*>")


def _first_difference(what: str, wanted: list, found: list) -> list:
    """One line naming where `found` leaves `wanted`, or [] when they are the same."""
    for position, (left, right) in enumerate(zip(wanted, found)):
        if left != right:
            return ["{} {}: {!r} in the original, {!r} in the translation".format(what, position + 1, left, right)]
    if len(wanted) != len(found):
        return ["{}: {} in the original, {} in the translation".format(what, len(wanted), len(found))]
    return []


def differences(original: str, translation: str) -> list:
    """
    Every way `translation` departs from the structure of `original`. Block elements are compared in order; inline
    elements and code inside a sentence are compared as a set with counts, since a translation may reorder a sentence.
    """
    found = _first_difference("block element", _BLOCK.findall(original), _BLOCK.findall(translation))
    found += _first_difference("code block", _PRE.findall(original), _PRE.findall(translation))
    found += _first_difference("element", sorted(_TAG.findall(original)), sorted(_TAG.findall(translation)))
    found += _first_difference("code", sorted(_CODE.findall(original)), sorted(_CODE.findall(translation)))
    return found


if __name__ == "__main__":
    problems = differences(*(Path(name).read_text(encoding="utf-8") for name in sys.argv[1:3]))
    for problem in problems:
        print("FAIL: " + problem)
    sys.exit(1 if problems else 0)
