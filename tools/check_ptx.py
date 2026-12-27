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
  * data files, formulas, alternative texts and the patterns of blanks agree,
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
IGNORED = {"qnum", "disqus", "shortname", "description", "toctree"}
TEXT_OPTIONS = r"answer_\w|feedback_\w|feedback|question|option_\d+|match_\d+"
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


def squeeze(text):
    return re.sub(r"\s+", "", text)


def content(text):
    """The lines of a data file, without blank ones at either end."""
    return "\n".join(ln.rstrip() for ln in text.strip("\n").split("\n")).strip()


def read_rst(path):
    """(names, code blocks, words, words that may be list numbers, other things) of an RST page."""
    source = path.read_text(encoding="utf-8").replace("\u200b", "").expandtabs(8)
    source = re.sub(r"(?m)^( +:tags:)(?=\S)", r"\1 ", source)
    lines = source.split("\n")
    more = {"data file": Counter(), "formula": Counter(), "alt text": Counter(), "pattern": Counter()}
    names, blocks, text = [], [], []
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r"\s*(?:#\. +)?\.\. +([\w-]+):: *(.*)$", line)
        if m:
            kind, arg, end = m[1], m[2].strip(), body_of(lines, i)
            if kind in IGNORED:
                i = end
                continue
            body = "\n".join(dedent_keep(lines[i + 1 : end]))
            if kind == "raw":
                for f in re.finditer(r"(?s)<pre[^>]* id=\"([^\"]+)\">\n(.*?)</pre>", body):
                    more["data file"][f[1], content(html.unescape(f[2]))] += 1
                for f in re.finditer(r"<img src=\"[^\"]*/([^\"/]+)\" id=\"([^\"]+)\"", body):
                    more["data file"][f[2], f[1]] += 1
                for f in re.finditer(r"alt=\"(image[^\"]*)\"", body):
                    more["alt text"][squeeze(f[1])] += 1
                for f in re.finditer(r"<p>([^<]+)</p>", body):
                    text.append(html.unescape(f[1]))
                i = end
                continue
            if kind == "datafile":
                file = re.search(r"(?m)^:fromfile: *(\S+)", body)
                if ":image:" in body:
                    more["data file"][arg, Path(file[1]).name] += 1
                elif file:
                    more["data file"][arg, content((path.parent / file[1]).read_text(encoding="utf-8"))] += 1
                else:
                    more["data file"][arg, content(re.sub(r"(?m)^:\w+:.*\n", "", body))] += 1
                i = end
                continue
            if kind == "math":
                more["formula"][squeeze(body)] += 1
                i = end
                continue
            for f in re.finditer(r"(?m)^\s*:alt: (.*(?:\n(?!\s*$|\s*:).*)*)", body if kind in ("image", "figure") else ""):
                more["alt text"][squeeze(f[1])] += 1
            if kind == "mchoice":
                for f in re.finditer(r"alt=\"([^\"]+)\"", body):
                    more["alt text"][squeeze(f[1])] += 1
            if kind == "fillintheblank":
                for k in range(i + 1, end):
                    f = re.match(r"(\s*(?:- +)?):((?:[^:\\]|\\.)+): +(\S.*)$", lines[k])
                    if f and f[2] not in ("practice", "topics"):
                        more["pattern"][f[2]] += 1
                        lines[k] = f[1] + f[3]
                    lines[k] = re.sub(r"(?i)\|blank\|", " ", lines[k])
            if kind == "csv-table" and ":file:" in body:
                text.append((path.parent / re.search(r":file: *(\S+)", body)[1]).read_text(encoding="utf-8"))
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
            if kind not in NAMED and kind not in ("tabbed", "tab", "image", "figure", "youtube", "datafile", "rst-class", "reveal", "include"):
                text.append(arg)
            i = j
            continue
        if re.match(r"\s*\.\. _[^:]+:\s*$", line):
            i += 1
            continue
        m = re.match(r"\.\. \[([^\]]+)\] (.*)", line)  # a footnote
        if m:
            text.append(m[2])
            i += 1
            continue
        joined_ref = re.sub(r" ?\[(\d|\*)\]_", "", line)
        if joined_ref != line:
            line = joined_ref
        if re.match(r"\s*\.\.( |$)", line):  # a comment
            i = body_of(lines, i)
            continue
        text.append(line)
        i += 1
    joined = "\n".join(text)
    joined = joined.replace(":skipreading:`True`", " ")
    joined = re.sub(r"(\\ )?:(sub|sup):`([^`]*)`(\\ )?", r"\3", joined)  # set as mathematics
    for f in re.finditer(r":math:`([^`]*)`", joined):
        more["formula"][squeeze(f[1])] += 1
    joined = re.sub(r":math:`[^`]*`", " ", joined)
    joined = re.sub(r"(?s):ref:`([^`<]*?)\s*(<[^`>]*>|)`", lambda f: f" {f[1] if f[2] else ''} ", joined)
    joined = joined.replace("&nbsp;", " ")
    # a number that starts a line may be a list number, or just the end of a sentence
    maybe = Counter(re.findall(r"(?m)^\s*(\d+|[a-e]|[IVX]+)\.\s", joined))
    joined = re.sub(r"(?m)^\s*(\d+|#|[a-e]|[IVX]+)\.\s", " ", joined)
    joined = re.sub(r"(?m)^\s*(single|pair|triple):", " ", joined)
    joined = joined.replace("Contributed Exercises", " ") if "{% for q in questions" in source else joined
    return names, blocks, Counter(WORD.findall(joined)), maybe, more


def dedent_keep(lines):
    margin = min((indent(ln) for ln in lines if ln.strip()), default=0)
    return [ln[margin:] for ln in lines]


def read_ptx(path):
    root = ET.parse(path).getroot()
    more = {"data file": Counter(), "formula": Counter(), "alt text": Counter(), "pattern": Counter()}
    for el in root.iter("datafile"):
        pre, image = el.find("pre"), el.find("image")
        if image is not None:
            what = Path(image.get("source")).name
        elif pre.get("source"):
            what = content((OUT / "assets" / pre.get("source")).read_text(encoding="utf-8"))
        else:
            what = content(pre.text)
            pre.text = None
        more["data file"][el.get("filename"), what] += 1
    for el in root.iterfind(".//interactive/shortdescription"):
        el.text = None  # written for this version
    for el in root.iter("image"):
        texts = [k for k in el if k.tag in ("shortdescription", "description")]
        more["alt text"][squeeze("".join(texts[-1].itertext()))] += 1
        for k in texts:
            el.remove(k)
    for el in root.iter("evaluate"):
        for test in el.iter("test"):
            compare = test[0]
            more["pattern"][compare.get("value") or compare.text.replace(r"\s+", " ")] += 1
            compare.text = None
    for el in root.iter("m", "md"):
        if not re.search(r"\\text|^[_^]", el.text):  # those stand for sub- and superscripts
            more["formula"][squeeze(el.text)] += 1
            el.text = None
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
    words = Counter()
    for el in root.iter():
        if isinstance(el.tag, str):
            if el.tag not in ("code", "tests"):
                words.update(WORD.findall(el.text or "") if el.tag != "m" else WORD.findall(re.sub(r"\\text|[{}_^]", "", el.text or "")))
            if el.tag == "url":
                words.update(WORD.findall(el.get("href")))
        words.update(WORD.findall(el.tail or ""))
    return names, blocks, words, more


def compare(rst, ptx):
    names, blocks, words, maybe, more = read_rst(rst)
    new_names, new_blocks, new_words, new_more = read_ptx(ptx)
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
    for what in more:
        old, new = more[what], new_more[what]
        for item in (old - new).elements():
            if what == "pattern" and item == "x" and new[".*"]:
                continue  # the catch-all, whose name in Runestone is x
            out.append(f"{what} lost: {str(item)[:90]}")
        for item in (new - old).elements():
            if what in ("data file", "formula"):
                out.append(f"{what} added: {str(item)[:90]}")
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
