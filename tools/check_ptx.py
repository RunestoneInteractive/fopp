#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["lxml>=5"]
# ///
"""Compare the PreTeXt chapters with their RST source, page by page.

    tools/check_ptx.py GeneralIntro SimplePythonData

Deliberately shares no code with rst2ptx.py. For every page it checks that
  * every interactive directive's name survives as a label or xml:id,
  * every line of code and of unit tests is there, unchanged and in order,
  * no word of the RST is missing from the PreTeXt (and none was invented).
Exit status 1 if anything is reported.
"""

import html
import json
import re
import sys
from collections import Counter
from pathlib import Path

from lxml import etree as ET

ROOT = Path(__file__).resolve().parent.parent
SRC, OUT = ROOT / "_sources", ROOT / "pretext"
XMLID = "{http://www.w3.org/XML/1998/namespace}id"

NAMED = {"activecode", "actex", "mchoice", "codelens", "parsonsprob", "fillintheblank", "poll",
         "shortanswer", "dragndrop", "clickablearea", "showeval", "question"}  # fmt: skip
CODE = {"activecode", "actex", "codelens", "sourcecode", "code-block", "code"}
IGNORED = {"qnum", "disqus", "raw", "shortname", "description", "toctree"}
TEXT_OPTIONS = r"answer_\w|feedback_\w|feedback|option_\d+|match_\d+|alt"
WORD = re.compile(r"[^\W_]+")


def indent(line):
    return len(line) - len(line.lstrip())


def body_of(lines, i):
    """Index just past the block indented under line i."""
    base, j = indent(lines[i]), i + 1
    while j < len(lines) and (not lines[j].strip() or indent(lines[j]) > base):
        j += 1
    return j


def dedent(lines):
    lines = [ln.rstrip().expandtabs(8) for ln in lines]
    margin = min((indent(ln) for ln in lines if ln), default=0)
    return [ln[margin:] for ln in lines if ln]


def read_rst(path):
    """(names, code blocks, words, words that may be list numbers) of an RST page."""
    lines = path.read_text(encoding="utf-8").split("\n")
    names, blocks, text = [], [], []
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r"\s*\.\. +([\w-]+):: *(.*)$", line)
        if m:
            kind, arg, end = m[1], m[2].strip(), body_of(lines, i)
            if kind in IGNORED:
                i = end
                continue
            if kind == "reveal" and any(":instructoronly:" in ln for ln in lines[i:end]):
                i = end
                continue
            if kind in NAMED:
                names.append(arg)
            j = i + 1
            while j < end and re.match(r"\s+:[\w-]+:", lines[j]):  # options
                o = re.match(rf"\s+:({TEXT_OPTIONS}):(.*)", lines[j])
                if o:
                    text.append(html.unescape(re.sub(r"</?\w+[^>]*>", " ", o[2])))
                j += 1
            if kind in CODE:
                block = lines[j:end]
                cut = next((k for k, ln in enumerate(block) if re.match(r"\s*~~~~+\s*$", ln)), None)
                if cut is not None:
                    text += block[:cut]
                    block = block[cut + 1 :]
                parts, part = [], []
                for ln in block:
                    if re.match(r"\s*====+\s*$", ln) and kind in ("activecode", "actex"):
                        parts.append(part)
                        part = []
                    else:
                        part.append(ln)
                parts.append(part)
                blocks.append((arg if kind in NAMED else None, [p for p in map(dedent, parts) if p]))
                if cut is not None and any(re.match(r"\s*\.\. ", ln) for ln in lines[j : j + cut]):
                    text = text[: len(text) - cut]
                    lines[i] = ""  # nested directives in the prompt: go through them again
                    lines[j + cut : end] = [""] * (end - j - cut)
                    i = j
                    continue
                i = end
                continue
            if kind not in NAMED and kind not in ("tabbed", "tab", "image", "youtube", "datafile", "rst-class", "reveal", "include"):
                text.append(arg)
            i = j
            continue
        if re.match(r"\s*\.\. _[^:]+:\s*$", line):
            i += 1
            continue
        if re.match(r"\s*\.\.( |$)", line):  # a comment
            i = body_of(lines, i)
            continue
        text.append(line)
        i += 1
    joined = "\n".join(text)
    joined = joined.replace(":skipreading:`True`", " ")
    joined = re.sub(r"(\\ )?:(sub|sup):`([^`]*)`(\\ )?", r"\3", joined)  # set as mathematics
    joined = re.sub(r":(ref|math):(?=`)", " ", joined)
    # a number that starts a line may be a list number, or just the end of a sentence
    maybe = Counter(re.findall(r"(?m)^\s*(\d+)\.\s", joined))
    joined = re.sub(r"(?m)^\s*(\d+|#)\.\s", " ", joined)
    joined = re.sub(r"(?m)^\s*(single|pair|triple):", " ", joined)
    joined = joined.replace("Contributed Exercises", " ") if "{% for q in questions" in path.read_text() else joined
    return names, blocks, Counter(WORD.findall(joined)), maybe


def read_ptx(path):
    root = ET.parse(path).getroot()
    names = {v for el in root.iter(ET.Element) for k, v in el.attrib.items() if k in ("label", XMLID)}
    blocks = []
    for prog in root.iter("program"):
        parent = prog.getparent()
        label = prog.get("label") or (parent.get("label") if parent.tag == "exercise" else None)
        parts = [dedent((el.text or "").split("\n")) for el in prog if el.tag in ("code", "tests")]
        blocks.append((label, [p for p in parts if p]))
    # wording that conversion supplies: showeval machinery, "Tip", short image descriptions
    for el in list(root.iter("{http://www.w3.org/1999/xhtml}*")):
        if ET.QName(el).localname == "script":
            el.text = " ".join(json.loads(re.search(r"steps = (\[.*?\n\]);", el.text, re.S)[1]))
            el.text = html.unescape(el.text)
        elif ET.QName(el).localname != "pre":
            el.text = None
    for el in root.iter("title"):
        if el.text == "Tip":
            el.text = None
    for el in root.iter("alert"):
        if el.text == "Tip:":
            el.text = None
    for el in root.iter("image"):
        if len(el) == 2:
            el.find("shortdescription").text = None
    words = Counter()
    for el in root.iter():
        if isinstance(el.tag, str):
            if el.tag not in ("code", "tests"):
                words.update(WORD.findall(el.text or "") if el.tag != "m" else WORD.findall(re.sub(r"\\text|[{}_^]", "", el.text or "")))
            if el.tag == "url" and not (el.text or len(el)):
                words.update(WORD.findall(el.get("href")))
            elif el.tag == "url":
                words.update(WORD.findall(el.get("href")))
        words.update(WORD.findall(el.tail or ""))
    return names, blocks, words


def compare(rst, ptx):
    names, blocks, words, maybe = read_rst(rst)
    new_names, new_blocks, new_words = read_ptx(ptx)
    out = [f"name lost: {n}" for n in names if n not in new_names]
    by_label = {label: parts for label, parts in new_blocks if label}
    unnamed = [parts for label, parts in new_blocks if not label]
    for name, parts in blocks:
        if name:
            if by_label.get(name) != parts:
                out.append(f"code differs: {name}")
        elif parts in unnamed:
            unnamed.remove(parts)
        else:
            out.append(f"code lost: {parts[0][0] if parts else '(empty)'}")
    for title, diff in (("missing", words - new_words), ("added", new_words - words - maybe)):
        if diff:
            out.append(f"words {title}: " + " ".join(f"{w}×{n}" if n > 1 else w for w, n in diff.most_common(60)))
    return out


def main():
    bad = pages = 0
    for chapter in sys.argv[1:] or sys.exit(__doc__):
        for rst in sorted((SRC / chapter).glob("*.rst")):
            ptx = OUT / chapter / f"{rst.stem}.ptx"
            if rst.stem == "toctree":
                continue
            pages += 1
            found = compare(rst, ptx) if ptx.exists() else ["page not converted"]
            bad += bool(found)
            for message in found:
                print(f"{chapter}/{rst.stem}: {message}")
    print(f"{pages} pages checked, {bad} with differences")
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
