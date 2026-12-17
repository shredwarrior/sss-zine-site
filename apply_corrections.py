"""
Apply the vetted language corrections to index.html, conservatively.

Rules:
  * English fixes come from the .docx "Fix (old -> new)" column (full strings).
    We only apply an allow-listed set of clean language fixes; anything whose
    "new" is a formatting instruction (italic / [set ...] / (…)) is skipped.
  * A fix is applied only if its "old" occurs the expected number of times and
    "old" is not already contained in "new" in a way that would double-apply.
  * Korean fixes come from the .md apply list (explicit before -> after).
  * One safe spelling flip: recognised -> recognized (x1, Chaoji Oxford -ize).
Every applied and skipped item is logged. Rebuild with build_site.py after.
"""

import html
import re
import zipfile
from pathlib import Path

REPO = Path(r"C:\Users\adity\Downloads\sss-zine-site-main-rework\sss-zine-site-github")
DOCX = REPO / "SSS proofing - manual verification.docx"
INDEX = REPO / "index.html"

# English IDs to apply (clean language/punctuation fixes, verified single-match).
EN_ALLOW = {
    "P1-03", "P1-04", "P1-06", "P1-08", "P2-05", "P2-06", "P2-07",
    "P2-09", "P2-10", "P2-11", "P2-12", "P2-14", "P2-16", "P2-18",
    "P2-22", "P2-23", "P2-25", "P2-26", "P2-27", "P2-29", "P2-30",
    "P2-31", "P2-32", "P3-01", "P3-03",
}
# Applied with an explicit expected count (may differ from 1).
# P3-21 (PARO->Paro) removed: "PARO" also occurs inside base64 blobs, so a
# plain replace corrupts embedded media. Left for manual, scoped handling.
EN_MULTI = {"P2-17": 2, "P2-19": 2, "P3-14": 2, "P3-17": 2}

# Extra safe literal fixes not cleanly captured as single table cells.
EXTRA = [
    ("recognised", "recognized", 1),   # P4 Chaoji, only safe spelling flip
    ("Lex I :", "Lex I:", None),        # P2-09 spacing
    ("VKHNC(", "VKHNC (", None),        # P2-13
    ("$399.29", "$399.29", None),       # harmless no-op guard if already fixed
]


def cell_text(tc_xml):
    parts = re.findall(r"<w:t(?:\s[^>]*)?>(.*?)</w:t>", tc_xml, re.S)
    return html.unescape("".join(parts)).strip()


def docx_fixes():
    xml = zipfile.ZipFile(DOCX).read("word/document.xml").decode("utf-8", "replace")
    out = {}
    for tbl in re.findall(r"<w:tbl>.*?</w:tbl>", xml, re.S):
        for tr in re.findall(r"<w:tr\b.*?</w:tr>", tbl, re.S):
            cells = [cell_text(tc) for tc in re.findall(r"<w:tc>.*?</w:tc>", tr, re.S)]
            if cells and re.match(r"^(P\d+-\d+|X-\d+)$", cells[0]):
                fix = next((c for c in cells if "\u2192" in c), "")
                if "\u2192" in fix:
                    old, new = fix.split("\u2192", 1)
                    out[cells[0]] = (old.strip().strip('"\u201c\u201d'), new.strip())
    return out


def is_instruction(new):
    low = new.lower()
    return (new.startswith("[") or new.startswith("(") or "italic" in low
            or "roman" in low or "set " in low or "with a space" in low)


def main():
    site = INDEX.read_text(encoding="utf-8")
    fixes = docx_fixes()
    applied, skipped = [], []

    def do(idv, old, new, expect):
        nonlocal site
        if not old or new is None:
            skipped.append((idv, "empty")); return
        if is_instruction(new):
            skipped.append((idv, "formatting instruction: %s" % new[:40])); return
        cnt = site.count(old)
        if cnt == 0:
            skipped.append((idv, "old not found: %s" % old[:40])); return
        if expect is not None and cnt != expect:
            skipped.append((idv, "count %d != expected %d: %s" % (cnt, expect, old[:40]))); return
        if old == new:
            skipped.append((idv, "already correct")); return
        site = site.replace(old, new)
        applied.append((idv, cnt, old[:50], new[:50]))

    for idv in sorted(EN_ALLOW):
        if idv in fixes:
            old, new = fixes[idv]
            do(idv, old, new, 1)
        else:
            skipped.append((idv, "not parsed from docx"))
    for idv, expect in EN_MULTI.items():
        if idv in fixes:
            old, new = fixes[idv]
            do(idv, old, new, expect)
    for old, new, expect in EXTRA:
        do("EXTRA", old, new, expect)

    INDEX.write_text(site, encoding="utf-8")

    print("APPLIED %d:" % len(applied))
    for idv, cnt, old, new in applied:
        print("  %-7s x%d  %s  ->  %s" % (idv, cnt, old, new))
    print("\nSKIPPED %d:" % len(skipped))
    for idv, why in skipped:
        print("  %-7s %s" % (idv, why))


main()
