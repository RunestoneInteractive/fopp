#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["docutils>=0.21", "lxml>=5", "pillow>=10"]
# ///
"""Convert the RST source of this book (_sources/) to PreTeXt (pretext/).

    tools/rst2ptx.py FrontBackMatter GeneralIntro SimplePythonData

The conversion is mechanical: prose, code and tests are carried over verbatim.
Constructs with no PreTeXt form are listed in tools/dropped.md; a directive the
converter does not know is an error, never silently skipped.

Re-running overwrites the generated .ptx files of the named chapters, so fix
problems here (or in PATCHES) for as long as the book is being converted.
"""

import ast
import html
import json
import re
import shutil
import sys
from pathlib import Path

from docutils import nodes
from docutils.core import publish_doctree
from docutils.parsers.rst import Directive, directives, roles
from lxml import etree as ET
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "_sources"
OUT = ROOT / "pretext"
ASSETS = OUT / "assets"
XML = "{http://www.w3.org/XML/1998/namespace}"
XI = "http://www.w3.org/2001/XInclude"
XHTML = "http://www.w3.org/1999/xhtml"

# Repairs of RST typos, applied to the text before parsing: file -> [(old, new)]
PATCHES = {
    "index.rst": [
        (
            "GitHub <https://github.com/RunestoneInteractive>",
            "`GitHub <https://github.com/RunestoneInteractive>`_",
        )
    ],
    "GeneralIntro/Glossary.rst": [
        (
            "***syntax error***, ***semantic error***, and ***runtime error***",
            "**syntax error**, **semantic error**, and **runtime error**",
        )
    ],
    "Conditionals/Logicaloperators.rst": [
        (".. index::logical operator\n   operator;", ".. index:: logical operator\n   pair: operator;"),
    ],
    "Projects/encryption.rst": [
        # the instructions belong to the exercise that follows them
        (
            "The letters on the left correspond to",
            ".. dragndrop:: act_enc_match1\n"
            "    :match_1: b|||o\n    :match_2: c|||p\n    :match_3: l|||y\n    :match_4: g|||t\n\n"
            "    The letters on the left correspond to",
        ),
        (
            ".. dragndrop:: act_enc_match1\n    :match_1: b|||o\n    :match_2: c|||p\n"
            "    :match_3: l|||y\n    :match_4: g|||t\n\n\n",
            "\n",
        ),
    ],
    "Projects/scaffolded_code.rst": [
        # a matching exercise needs a statement, and this one had none
        (
            "black, white, red, blue and green\n\nNow it is",
            "black, white, red, blue and green\n\n   Match each function to its effect.\n\nNow it is",
        )
    ],
    "Projects/sentiment_analysis.rst": [(r"\prod{P(x_i | C)" + "\n", r"\prod{P(x_i | C)}" + "\n")],
    "Projects/clustering.rst": [
        # sublists need blank lines around them
        ("some predetermined limit.\n    1. ", "some predetermined limit.\n\n    1. "),
        (r"  math:`dist = \sqrt{x^ + y^2", r"  :math:`dist = \sqrt{x^2 + y^2"),
    ],
    # the old video is gone; this episode is on the official channel of the show
    "Projects/monte_carlo_simulations.rst": [
        (".. youtube:: 5-pEPE4LCFE", ".. youtube:: A7hzHyTndTE"),
        ('"Big Deal of the Day" at around 18:30', '"Big Deal of the Day" at around 17:30'),
    ],
    "Projects/diy_google.rst": [
        ("from the page text\n   a. ", "from the page text\n\n   a. "),
        ("regex search / replace\n3. ", "regex search / replace\n\n3. "),
        # the old address of the page; this one works wherever the book is served
        ('href="/runestone/static/fopp/_static/home.html"', 'href="external/static/home.html"'),
        ('get("/runestone/static/fopp/_static/home.html"', 'get("external/static/home.html"'),
    ],
}

# Alternative text over PreTeXt's 125 character advice becomes a <description>;
# these are the matching concise <shortdescription>s.
SHORT_ALT = {
    "SimplePythonData/Figures/function_object.png": "A function drawn as a factory, with three inputs on top and an output at the bottom",
    "SimplePythonData/Figures/function_calls.gif": "Animation of inputs entering a function, drawn as a factory, and a return value leaving it",
    "SimplePythonData/Figures/square_function.gif": "Animation of the square function taking 4 as input and returning 16",
    "SimplePythonData/Figures/type_cast.gif": "Animation of a runtime error from joining a string and an integer, fixed by converting with str",
    "PythonTurtle/Figures/TurtleLineToWest.png": "A line drawn toward the west by a turtle",
    "PythonTurtle/Figures/TwoTurtles1.png": "A blue capital L drawn by one turtle and an orange line to the west drawn by another",
    "PythonTurtle/Figures/TwoTurtlesL.png": "A blue line to the north and an orange line to the east, drawn by two turtles from one point",
    "Functions/Figures/function_call.gif": "Animation of three inputs entering a box labeled function and one output leaving it",
    "MoreAboutIteration/Figures/while_flow.png": "Flowchart of a while loop: the body repeats for as long as the condition is True",
    "MoreAboutIteration/Figures/while_loop.png": "Diagram of a while loop between two code blocks, with an arrow from the end of the body to its start",
    "MoreAboutIteration/Figures/while_and_break.png": "Diagram of a while loop in which break jumps past the rest of the body and out of the loop",
    "MoreAboutIteration/Figures/while_and_continue.png": "Diagram of a while loop in which continue skips the rest of the body and returns to the condition",
}

# Images that have no alternative text in the RST
NEW_ALT = {
    "FrontBackMatter/Figures/LearningZones.png": "Three nested circles: the Comfort Zone inside the Learning Zone inside the Panic Zone, each labeled with feelings",
    "Debugging/Figures/error_dist.png": "Bar chart of error types: SyntaxError 45 percent, NameError 18, TypeError 12, ValueError 8, all others 5 or less",
    "PythonTurtle/Figures/star.png": "A five-pointed star drawn with five crossing lines",
    "PythonTurtle/Figures/tess_clock1.png": "A clock face: twelve turtle shapes and tick marks in a circle around a central turtle, on light green",
    "Iteration/Figures/new_flowchart_for.png": "Flowchart of a for loop: until all items have had a turn, assign the next item and execute the loop body",
    "Iteration/Figures/image.png": "A grid of pixels with columns 0 to w-1 and rows 0 to h-1; the pixel at column c, row r is colored",
    "Conditionals/Figures/flowchart_if_else.png": "Flowchart: a condition leads to statements_1 if True or statements_2 if False, then the paths rejoin",
    "Conditionals/Figures/flowchart_if_only.png": "Flowchart: if the condition is True the statements run, otherwise they are skipped",
    "Conditionals/Figures/flowchart_nested_conditional.png": "Flowchart: if x < y is True, statements_a; if False, a second test, x > y, chooses statements_b or statements_c",
    "Conditionals/Figures/flowchart_chained_conditional.png": "Flowchart: x < y True runs statements_a; else x > y True runs statements_b; else statements_c",
    "Conditionals/Figures/conditionals_overview.png": "Overview: exactly one if, any number of elif, at most one else; only the first block whose condition is True runs",
    "Conditionals/Figures/valid_conditionals.png": "Valid orders between code blocks: if; if, else; if, elif, else; if, elif, elif",
    "Files/Figures/ExampleFileHierarchy.png": "Folder tree: myFiles holds otherFiles (extraData) and allProjects (myData, myProject), with the files in each",
    "Functions/Figures/blackboxproc.png": "An arrow labeled needs enters a box labeled Function (procedure)",
    "Functions/Figures/blackboxfun.png": "An arrow labeled needs enters a box labeled Fruitful Function, and one labeled return leaves it",
    "Functions/Figures/squarefun.png": "A box labeled square needs some number and returns the square of that number",
    "Projects/Figures/bar_chart.png": "Bar chart of the number of loans per country; the Philippines has the most, then Kenya and Cambodia",
    "Projects/Figures/histogram.png": "Histogram of loan amounts: most loans are under 1000 dollars, with a long tail to about 9000",
    "Projects/Figures/anscombe_512.svg.png": "Four scatter plots with the same fitted line: scattered, curved, a line with an outlier, and a vertical line with an outlier",
    "Projects/Figures/The_Citadel.png": "A stone gate with the Roman numeral MDCCCCIV carved above its arch",
    "Projects/Figures/pizza_best_fit.png": "Scatter plot of pizza price by diameter with the fitted line 0.976x + 1.97",
    "Projects/Figures/enigma.jpg": "An Enigma machine, with its rotors, lamps, keyboard and plugboard",
    "Projects/Figures/caesar_wheel.jpg": "A brass cipher wheel with two rings of letters",
    "static/GoldenGateBridgeCC.png": "The Golden Gate Bridge over the bay",
    "static/noisyman.png": "A black and white portrait of a smiling man with a beard, covered in white specks",
    "static/ducky.jpg": "A yellow rubber duck on a bright green background",
    "static/yawning_squirrel.jpg": "A squirrel with its mouth wide open",
    "static/LutherBellPic.jpg": "The bell at Luther College",
    "PythonModules/Figures/xkcd_python.png": "XKCD comic: a person flies after typing import antigravity in Python",
    "Projects/Figures/xkcd_sustainable.png": "XKCD comic: on a log scale the word sustainable grows in a straight line until 2109, when it is every word",
    "Projects/Figures/xkcd_log_scale.png": "XKCD comic: a fuel chart on folded paper, as uranium's bar is far too tall without a log scale",
    "Projects/Figures/men_women_height_histogram.jpg": "Overlapping histograms of heights: women centered near 65 inches and men near 70",
    "Projects/Figures/2DRotation.png": "Diagram of a point rotated about the origin, with the formulas for its new coordinates",
}

# PreTeXt does not fetch images from other sites: these copies are kept in assets.
# 2DRotation.bmp is gone from its site and came from the Internet Archive.
REMOTE = {
    "https://imgs.xkcd.com/comics/python.png": "PythonModules/Figures/xkcd_python.png",
    "https://imgs.xkcd.com/comics/sustainable.png": "Projects/Figures/xkcd_sustainable.png",
    "https://imgs.xkcd.com/comics/log_scale.png": "Projects/Figures/xkcd_log_scale.png",
    "https://imgs.xkcd.com/comics/password_strength.png": "Projects/Figures/xkcd_password_strength.png",
    "http://www.usablestats.com/images/men_women_height_histogram.jpg": "Projects/Figures/men_women_height_histogram.jpg",
    "http://robgrondahl.com/MPG/Wiki/2DRotation.bmp": "Projects/Figures/2DRotation.png",
}

# The xkcd comics: number and title, for the credit line their license asks for
XKCD = {
    "python.png": (353, "Python"),
    "sustainable.png": (1007, "Sustainable"),
    "log_scale.png": (1162, "Log Scale"),
    "password_strength.png": (936, "Password Strength"),
}

# Pages that only introduce the Contributed Exercises template, which is dropped
EMPTY_PAGES = {"TestCases/Exercises.rst", "BuildingPrograms/Exercises.rst"}

# A readable answer for the blanks whose correct answer is a regular expression
BLANK_ANSWERS = {
    "assess_question3_3_1_1": ['["holiday", "celebrate!", "company"]'],
    "act_rom1": ["MCMIV"],
}

JQUERY = '<script src="https://cdnjs.cloudflare.com/ajax/libs/jquery/2.2.4/jquery.min.js"></script>\n'
JEXCEL = JQUERY + """\
<script src="https://cdnjs.cloudflare.com/ajax/libs/numeral.js/2.0.6/numeral.min.js"></script>
<script src="../static/excel-formula.min.js"></script>
<script src="https://cdnjs.cloudflare.com/ajax/libs/jexcel/2.0.2/js/jquery.jexcel.js"></script>
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/jexcel/2.0.2/css/jquery.jexcel.min.css" type="text/css" />
"""
# Raw HTML that is a small program of its own becomes a page in an iframe:
# a word it contains -> (name, title, what the RST page itself used to load, size, description)
DEMOS = {
    "kmeans-vis": (
        "kmeans",
        "Visualizing K-Means Clustering",
        """\
<script src="https://cdnjs.cloudflare.com/ajax/libs/jquery/2.2.4/jquery.min.js"></script>
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/twitter-bootstrap/3.4.1/css/bootstrap.min.css" type="text/css" />
""",
        "700:850",
        "Points and centroids in a plane; the algorithm assigns points to clusters step by step",
    ),
    "id=\"my\"": (
        "cookies",
        "Cookies in two bowls",
        JQUERY,  # the page loads the rest itself
        "700:620",
        "A spreadsheet of Oreos and Chips Ahoy! in two bowls, with the probabilities computed from them",
    ),
    "climate_words": (
        "climate_words",
        "Word counts in tweets",
        JEXCEL,
        "700:500",
        "A spreadsheet of words with their counts in Y tweets, in N tweets, and in total",
    ),
}

dropped = []  # (file, line, what)
problems = []  # messages for the person running the conversion


# ---------------------------------------------------------------- RST parsing


class rs(nodes.General, nodes.Element):
    """A Runestone (or Sphinx) directive, waiting to be converted."""


class AnyOption(dict):
    """An option_spec that accepts every option, value unchanged."""

    def __bool__(self):
        return True

    def __getitem__(self, key):
        return lambda value: value or ""


class RS(Directive):
    has_content = True
    optional_arguments = 1
    final_argument_whitespace = True
    option_spec = AnyOption()

    def run(self):
        node = rs()
        node["kind"] = self.name
        node["arg"] = self.arguments[0].strip() if self.arguments else ""
        node["opts"] = dict(self.options)
        node["lines"] = list(self.content)
        node.line = self.lineno
        prose = self.content
        if self.name in ("activecode", "actex"):
            cut = split_at(self.content, r"~~~~+\s*$")
            node["code"] = list(self.content[cut + 1 :] if cut is not None else self.content)
            prose = self.content[:cut] if cut is not None else None
        elif self.name == "parsonsprob":
            cut = split_at(self.content, r"-----+\s*$")
            node["code"] = list(self.content[cut + 1 :])
            prose = self.content[:cut]
        elif self.name in VERBATIM:
            prose = None
        if prose:
            self.state.nested_parse(prose, self.content_offset, node)
        return [node]


def split_at(lines, pattern):
    for i, line in enumerate(lines):
        if re.match(pattern, line):
            return i
    return None


VERBATIM = {"codelens", "sourcecode", "code-block", "code", "raw", "index", "showeval",
            "datafile", "youtube", "disqus", "qnum", "image"}  # fmt: skip
KNOWN = VERBATIM | {
    "activecode", "actex", "mchoice", "parsonsprob", "poll", "shortanswer", "question",
    "fillintheblank", "dragndrop",
    "tabbed", "tab", "reveal", "note", "tip", "caution", "admonition", "sidebar",
    "glossary", "shortname", "description", "rst-class",
}  # fmt: skip


class RSNoArgument(RS):
    """The text of these may begin right below the directive; it is not an argument."""

    optional_arguments = 0


for _name in KNOWN:
    bare = _name in ("note", "tip", "caution", "glossary")
    directives.register_directive(_name, RSNoArgument if bare else RS)


class ref(nodes.Inline, nodes.TextElement):
    pass


def ref_role(name, rawtext, text, lineno, inliner, options=None, content=None):
    m = re.match(r"(?s)(.*?)\s*<([^>]+)>$", text)
    title, target = (m[1], m[2]) if m else ("", text)
    node = ref(rawtext, title)
    node["target"] = target.strip().lower()
    return [node], []


def skip_role(name, rawtext, text, lineno, inliner, options=None, content=None):
    return [], []


class blank(nodes.Inline, nodes.TextElement):
    pass


def blank_role(name, rawtext, text, lineno, inliner, options=None, content=None):
    return [blank()], []


roles.register_canonical_role("blank", blank_role)
roles.register_canonical_role("ref", ref_role)
roles.register_canonical_role("skipreading", skip_role)

SETTINGS = {
    "doctitle_xform": False,
    "report_level": 2,
    "halt_level": 5,
    "file_insertion_enabled": True,
    "input_encoding": "utf-8",
    "smart_quotes": False,
}


def parse(path):
    rel = str(path.relative_to(SRC))
    text = path.read_text(encoding="utf-8")
    for old, new in PATCHES.get(rel, []):
        assert old in text, f"{rel}: patch no longer applies: {old!r}"
        text = text.replace(old, new)
    text = re.sub(r"(?m)^( +:tags:)(?=\S)", r"\1 ", text)
    text = text.replace("\u200b", "")
    text = re.sub(r"(?i)\|blank\|", ":blank:`-`", text)
    return publish_doctree(text, source_path=str(path), settings_overrides=SETTINGS)


# ------------------------------------------------------------------- helpers


def E(tag, *children, **attrs):
    el = ET.Element(tag)
    for key, value in attrs.items():
        if value is not None:
            el.set(XML + "id" if key == "xmlid" else key.replace("_", "-"), str(value))
    for child in children:
        add(el, child)
    return el


def add(el, child):
    if child is None:
        return
    if isinstance(child, str):
        if len(el):
            el[-1].tail = (el[-1].tail or "") + child
        else:
            el.text = (el.text or "") + child
    elif isinstance(child, (list, tuple)):
        for c in child:
            add(el, c)
    else:
        el.append(child)


def static(name):
    """Copy a file of either _static folder into the assets."""
    file = next(p for p in (SRC / "_static" / name, ROOT / "_static" / name) if p.exists())
    (ASSETS / "static").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(file, ASSETS / "static" / name)
    return "static/" + name


def ident(text):
    text = re.sub(r"[^\w-]+", "-", text).strip("-").replace("--", "-")
    return text if re.match(r"[A-Za-z_]", text) else "id-" + text


def slug(text):
    return ident(re.sub(r"[^A-Za-z0-9 _-]+", "", text).strip().lower())


def code_text(lines):
    lines = [line.rstrip().expandtabs(8) for line in lines]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return "\n" + "".join(line + "\n" for line in lines)


CHARS = {"—": "mdash", "–": "ndash", "×": "times", "°": "degree", "“": "lq", "”": "rq"}


def typography(text, literal_ok=False):
    """Text as a list of strings and PreTeXt character elements."""
    text = text.replace("’", "'").replace("‘", "'").replace("\u200b", "")
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r" ?(---|—) ?", "—", text)
    text = re.sub(r"(?<=\w)--(?=\w)|(?<= )--(?= )", "–", text)
    out = []
    for part in re.split(r"(“[^“”]*”|[—–×°“”])", text):
        if len(part) > 1 and part[0] == "“":
            out.append(E("q", *typography(part[1:-1])))
        elif part in CHARS and part:
            out.append(E(CHARS[part]))
        elif part:
            out.append(part)
    return out


# ---------------------------------------------------------------- conversion


class Page:
    """The conversion of one RST file."""

    def __init__(self, path, page_id, labels):
        self.path = path
        self.rel = str(path.relative_to(SRC))
        self.chapter = path.parent.name
        self.id = page_id
        self.labels = labels
        self.pending_idx = []
        self.used_ids = {page_id}
        self.strong = "term"
        self.quote_next = False

    def drop(self, node, what):
        dropped.append((self.rel, node.line or 0, what))

    def warn(self, message):
        problems.append(f"{self.rel}: {message}")

    # ---- inline

    def inline(self, node):
        out = []
        kids = list(node.children)
        i = 0
        while i < len(kids):
            kid = kids[i]
            if isinstance(kid, (nodes.subscript, nodes.superscript)):
                # H\ :sub:`2`\ O and radius\ :sup:`2` become mathematics
                mark = "_" if isinstance(kid, nodes.subscript) else "^"
                before = ""
                if out and isinstance(out[-1], str):
                    m = re.search(r"\w+$", out[-1])
                    if m:
                        before = m[0]
                        out[-1] = out[-1][: m.start()]
                after = ""
                if i + 1 < len(kids) and isinstance(kids[i + 1], nodes.Text):
                    rest = kids[i + 1].astext()
                    after = re.match(r"\w*", rest)[0]
                    kids[i + 1] = nodes.Text(rest[len(after) :])
                tex = (rf"\text{{{before}}}" if before else "") + f"{mark}{{{kid.astext()}}}"
                out.append(E("m", tex + (rf"\text{{{after}}}" if after else "")))
            elif isinstance(kid, nodes.Text):
                out.extend(typography(kid.astext()))
            elif isinstance(kid, (nodes.literal, nodes.title_reference)):
                out.append(E("c", re.sub(r"\n\s*", " ", kid.astext())))
            elif isinstance(kid, nodes.emphasis):
                out.append(E("em", *self.inline(kid)))
            elif isinstance(kid, nodes.strong):
                out.append(E(self.strong, *self.inline(kid)))
            elif isinstance(kid, nodes.math):
                out.append(E("m", kid.astext()))
            elif isinstance(kid, blank):
                out.append(E("fillin"))
            elif isinstance(kid, (nodes.footnote_reference, nodes.citation_reference)):
                if out and isinstance(out[-1], str):
                    out[-1] = out[-1].rstrip()
                out.append(self.footnote(kid))
            elif isinstance(kid, nodes.reference):
                out.append(self.link(kid))
            elif isinstance(kid, ref):
                out.append(self.xref(kid))
            elif isinstance(kid, nodes.inline):
                out.extend(self.inline(kid))
            elif isinstance(kid, (nodes.target, nodes.comment)):
                pass
            elif isinstance(kid, nodes.problematic):
                self.warn(f"problematic inline markup: {kid.astext()!r}")
                out.extend(typography(kid.astext()))
            else:
                raise NotImplementedError(f"{self.rel}: inline {type(kid).__name__}")
            i += 1
        return out

    def footnote(self, node):
        """The note itself, moved to the place that refers to it."""
        kinds = (nodes.footnote, nodes.citation)
        note = next(n for n in node.document.findall() if isinstance(n, kinds) and node["refid"] in n["ids"])
        paras = [k for k in note.children if isinstance(k, nodes.paragraph)]
        assert len(paras) == 1
        el = self.p(paras[0], "fn")
        if isinstance(note, nodes.citation):  # its name, which the text shows as well
            lead = E("term", *typography(node.astext()))
            lead.tail, el.text = ": " + (el.text or ""), None
            el.insert(0, lead)
        return el

    def link(self, node):
        url = node.get("refuri", "")
        m = re.match(r"/runestone/books/published/fopp/(\w+)/(\w+)\.html$", url)
        if m:
            target = ident(m[1]) if m[2] == "toctree" else PAGE_IDS[SRC / m[1] / f"{m[2]}.rst"]
            return E("xref", *typography(node.astext()), ref=target, text="custom")
        if url == "/runestone/books/published/fopp/index.html":  # it says "12.1-12.5"
            return E("xref", *typography(node.astext()), ref="Functions", text="custom")
        if url.startswith("mailto:"):
            return E("email", url[7:])
        if not url:
            self.warn(f"link without a URL: {node.astext()!r}")
            return E("em", *self.inline(node))
        if re.match(r"/(runestone|ns)/", url):
            self.warn(f"hard-coded Runestone URL: {url}")
        text = node.astext()
        if text == url:
            return E("url", href=url)
        visual = re.sub(r"^https?://(www\.)?|/$", "", url)
        return E("url", *self.inline(node), href=url, visual=visual)

    def xref(self, node):
        target = self.labels.get(node["target"])
        if not target:
            self.warn(f"unknown reference target: {node['target']}")
            return E("em", *typography(node.astext() or node["target"]))
        if node.astext():
            return E("xref", *typography(node.astext()), ref=target, text="custom")
        return E("xref", ref=target, text="title")

    def p(self, node, tag="p"):
        content = self.inline(node)
        # leading and trailing space means nothing here
        if content and isinstance(content[0], str):
            content[0] = content[0].lstrip()
        if content and isinstance(content[-1], str):
            content[-1] = content[-1].rstrip()
        return E(tag, *content)

    def paragraph(self, node):
        only = [k for k in node.children if not (isinstance(k, nodes.Text) and not k.strip())]
        if not only:
            return []
        saved = self.strong
        if len(only) == 1 and isinstance(only[0], nodes.strong):
            self.strong = "alert"  # a run-in heading, such as "Check your understanding"
        el = self.p(node)
        self.strong = saved
        return [] if not len(el) and not (el.text or "").strip() else [el]

    # ---- blocks

    def blocks(self, node_list):
        out = []
        for node in node_list:
            if isinstance(node, rs) and node["kind"] == "reveal" and "instructoronly" not in node["opts"]:
                self.reveal(node, out)
                continue
            new = self.block(node)
            if len(new) == 1 and new[0].tag == "p" and len(new[0]) == 1 and new[0][0].tag == "md":
                if out and out[-1].tag == "p" and not new[0].text:  # a display ends its paragraph
                    out[-1].append(new[0][0])
                    continue
            if self.pending_idx:
                for el in new:
                    if el.tag == "p":
                        text, el.text = el.text, None
                        for k, idx in enumerate(self.pending_idx):
                            el.insert(k, idx)
                        self.pending_idx[-1].tail = text
                        self.pending_idx = []
                        break
            out.extend(new)
        return out

    def block(self, node):
        if isinstance(node, rs):
            return getattr(self, "do_" + node["kind"].replace("-", "_"))(node)
        name = type(node).__name__
        method = getattr(self, "on_" + name, None)
        if method is None:
            raise NotImplementedError(f"{self.rel}:{node.line}: block {name}")
        return method(node)

    def on_paragraph(self, node):
        return self.paragraph(node)

    def on_comment(self, node):
        text = node.astext()
        if "Copyright (C)" in text or not text.strip():
            return []
        comment = ET.Comment(" " + re.sub(r"--+", "-", " ".join(text.split())) + " ")
        return [comment]

    def on_target(self, node):
        return []

    on_substitution_definition = on_footnote = on_citation = on_target

    def on_math_block(self, node):
        return [E("p", E("md", " ".join(node.astext().split())))]

    def on_figure(self, node):
        assert len(node.children) == 1
        return [self.picture(node.children[0]["uri"], "", "")]

    def on_system_message(self, node):
        if node["level"] < 2:
            return []
        self.warn("docutils: " + node.astext())
        return []

    def items(self, node, tag):
        depth, up = 0, node
        while up is not None:
            depth += isinstance(up, nodes.bullet_list)
            up = up.parent
        if tag == "ul" and depth > 4:  # as deep as PreTeXt goes: these items become paragraphs
            return [b for item in node.children for b in self.blocks(item.children)]
        lst = E(tag)
        for item in node.children:
            lst.append(E("li", *(self.blocks(item.children) or [E("p")])))
        real = [[b for b in li if b.tag is not ET.Comment] for li in lst]
        if tag == "ol" and all(li and li[-1].tag == "exercise" for li in real):
            return [self.absorb(list(li)) for li in lst]  # exercises number themselves
        return [E("p", lst)]

    def absorb(self, parts):
        """One exercise, with the blocks before it moved into its statement."""
        el = parts[-1]
        for k, b in enumerate(parts[:-1]):
            (el if b.tag is ET.Comment else el.find("statement")).insert(k, b)
        return el

    def on_bullet_list(self, node):
        return self.items(node, "ul")

    def on_enumerated_list(self, node):
        return self.items(node, "ol")

    def on_definition_list(self, node):
        bodies = [next(k for k in item.children if isinstance(k, nodes.definition)) for item in node.children]
        lists = (nodes.bullet_list, nodes.enumerated_list)
        if len(bodies) == 1 or all(isinstance(b.children[0], lists) for b in bodies):
            # not definitions: a line of text with something indented below it
            out = []
            for item, body in zip(node.children, bodies, strict=True):
                out += [self.p(next(k for k in item.children if isinstance(k, nodes.term))), *self.blocks(body.children)]
            return out
        dl = E("dl")
        for item in node.children:
            term = next(k for k in item.children if isinstance(k, nodes.term))
            body = next(k for k in item.children if isinstance(k, nodes.definition))
            dl.append(E("li", self.p(term, "title"), *self.blocks(body.children)))
        return [E("p", dl)]

    def on_literal_block(self, node):
        return [E("pre", code_text(node.astext().split("\n")))]

    def on_doctest_block(self, node):
        return [E("pre", code_text(node.astext().split("\n")))]

    def on_block_quote(self, node):
        inner = self.blocks(node.children)
        self_quote, self.quote_next = self.quote_next, False
        if all(el.tag == "p" and not len(el.findall("ol") + el.findall("ul")) for el in inner):
            return [E("blockquote", *inner)]
        return inner  # accidental indentation of something that is not a quotation

    def on_line_block(self, node):
        lines = [ln.astext() for ln in node.children]
        return [E("p", *typography(" ".join(lines)))]

    def on_table(self, node):
        tabular = E("tabular")
        if any("stub" in c.attributes for c in node.findall(nodes.colspec)):
            tabular.set("row-headers", "yes")
        head = node.next_node(nodes.thead)
        rows = [(r, True) for r in (head.children if head else [])]
        rows += [(r, False) for r in node.next_node(nodes.tbody).children]
        spanning = {}  # column -> a cell that reaches into the next row, where it is repeated
        for row, is_head in rows:
            r = E("row", header="yes" if is_head else None)
            entries = list(row.children)
            if not any(e.astext() for e in entries):
                continue
            for column, entry in sorted(spanning.items()):
                entries.insert(column, entry)
            spanning = {c: e for c, e in enumerate(row.children) if e.get("morerows")}
            for entry in entries:
                paras = self.blocks(entry.children)
                if len(paras) == 1 and paras[0].tag == "p" and not paras[0].findall("*/li"):
                    paras[0].tag = "cell"
                    r.append(paras[0])
                else:
                    r.append(E("cell", *paras))
                if entry.get("morecols"):
                    r[-1].set("colspan", str(entry["morecols"] + 1))
            tabular.append(r)
        title = next((k for k in node.children if isinstance(k, nodes.title)), None)
        return [E("table", self.p(title, "title"), tabular)] if title else [tabular]

    # ---- directives without a counterpart

    def do_qnum(self, node):
        return []  # numbering is automatic

    def do_shortname(self, node):
        self.drop(node, f"`{node['kind']}` metadata: {node['arg']}")
        return []

    do_description = do_shortname

    def do_disqus(self, node):
        self.drop(node, f"Disqus thread `{node['opts'].get('identifier', '')}`")
        return []

    def do_raw(self, node):
        if "{% for q in questions" in "\n".join(node["lines"]):
            self.drop(node, "Contributed Exercises template")
            return []
        text = "\n".join(node["lines"]).strip("\n")
        m = re.fullmatch(r"(?s)<pre( hidden)? id=\"([^\"]+)\">\n(.*?)\s*</pre>\s*", text)
        if m:
            return [self.datafile(m[2], f"{self.id}-{slug(m[2].replace('.', '-'))}",
                                  E("pre", "\n" + html.unescape(m[3]) + "\n"), hide=bool(m[1]))]  # fmt: skip
        m = re.match(r"<img src=\"\.\./_static/([^\"]+)\" id=\"([^\"]+)\"(?:\s+alt=\"([^\"]+)\")?\s*>", text)
        if m:
            left = re.sub(r"<[^>]+>", "", text).strip()
            assert left in ("", m[2]), left  # the file name is shown with every data file
            image = self.picture("../_static/" + m[1], m[3] or "", "")
            return [self.datafile(m[2], f"{self.id}-{slug(m[2].replace('.', '-'))}", image)]
        if "licenses/by-sa/4.0" in text:
            url = "http://creativecommons.org/licenses/by-sa/4.0/"
            name = "Creative Commons Attribution-ShareAlike 4.0 International License"
            self.drop(node, "Creative Commons badge (the license text is kept)")
            return [E("p", "This work is licensed under a ", E("url", name, href=url, visual=url[7:-1]), ".")]
        m = re.fullmatch(r'(?s)<div class="alert alert-info">\s*<p>([^<]*)</p>\s*</div>\s*', text)
        if m:
            return [E("note", E("p", *typography(html.unescape(m[1]).strip())))]
        for word, (name, title, head, aspect, about) in DEMOS.items():
            if word in text:
                return [self.demo(text, name, title, head, aspect, about)]
        raise NotImplementedError(f"{self.rel}:{node.line}: raw HTML")

    def demo(self, text, name, title, head, aspect, about):
        text = text.replace("../_static/", "../static/")
        # this one fails as it loads, and nothing uses it
        text = re.sub(r'\s*<script src="https://bossanova\.uk[^>]*></script>', "", text)
        for file in re.findall(r"\.\./static/([\w.-]+)", head + text):
            static(file)
        page = (f'<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8" />\n<title>{title}</title>\n'
                f"{head}</head>\n<body>\n{text}\n</body>\n</html>\n")  # fmt: skip
        (ASSETS / "Projects").mkdir(parents=True, exist_ok=True)
        (ASSETS / "Projects" / f"{name}.html").write_text(page, encoding="utf-8")
        return E("interactive", E("shortdescription", about), label=f"demo-{name}", iframe=f"Projects/{name}.html",
                 width="100%", aspect=aspect)  # fmt: skip

    def datafile(self, name, label, content, **opts):
        attrs = {k: "yes" for k in ("editable", "hide") if opts.get(k)}
        return E("datafile", content, label=label, filename=name, rows=opts.get("rows"), **attrs)

    def do_datafile(self, node):
        opts, name = node["opts"], node["arg"]
        if "image" in opts:
            content = self.picture("../_static/" + Path(opts["fromfile"]).name, "", "")
        elif "fromfile" in opts:
            file = self.path.parent / opts["fromfile"]
            text = file.read_text(encoding="utf-8")
            if len(text) > 20000 and not re.search("[&<]", text):  # PreTeXt does not escape these
                rel = "static/" + file.name if "_static" in opts["fromfile"] else f"{self.chapter}/{file.name}"
                (ASSETS / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, ASSETS / rel)
                content = E("pre", source=rel)
            else:
                content = E("pre", "\n" + text.rstrip("\n") + "\n")
            if name == "home.html":
                static(name)  # the text also refers to it as a web page
        else:
            content = E("pre", "\n" + "\n".join(node["lines"]).strip("\n") + "\n")
        return [self.datafile(name, slug(name.replace(".", "-")), content, rows=opts.get("rows"),
                              hide="hide" in opts, editable="edit" in opts)]  # fmt: skip

    def reveal(self, node, out):
        """Text behind a button is the solution of an exercise made from what precedes it."""
        inner = self.blocks(node.children)
        if len(inner) == 1 and inner[0].tag == "assemblage" and inner[0].findtext("title") == "Solution":
            inner = list(inner[0])[1:]
        if all(b.tag in ("program", ET.Comment) for b in inner):
            out.extend(inner)  # one example, that nothing asks the reader to open
            return
        before = out.pop()
        if before.tag != "exercise":
            assert before.tag in ("program", "p"), before.tag
            before = E("exercise", E("statement", before))
        before.append(E("solution", *inner))
        before.set("label", node["arg"]) if "label" not in before.attrib else None
        out.append(before)

    def do_reveal(self, node):
        if "instructoronly" in node["opts"]:
            self.drop(node, f"Instructor-only note `{node['arg']}`")
            return []
        raise AssertionError("handled in blocks()")

    def do_index(self, node):
        """Entries wait for the next paragraph, or for the end of the metadata."""
        text = " ".join([node["arg"], *node["lines"]])
        entries = []
        # The book is casual about "single:" lines, often following a comma list
        for line in [*node["arg"].split("\n"), *node["lines"]]:
            m = re.match(r"\s*(single|pair|triple|see):\s*(.*)", line)
            if m:
                entries.append([h.strip() for h in m[2].split(";") if h.strip()])
            else:
                entries.extend([w.strip()] for w in line.split(",") if w.strip())
        for heads in entries:
            if len(heads) == 1:
                idx = E("idx", heads[0])
            else:
                idx = E("idx", *[E("h", h) for h in heads])
            if ET.tostring(idx) not in [ET.tostring(i) for i in self.pending_idx]:
                self.pending_idx.append(idx)
        assert text.strip()
        return []

    # ---- directives: text and media

    def aside(self, node, tag, title=None):
        return [E(tag, E("title", *typography(title)) if title else None, *self.blocks(node.children))]

    def do_note(self, node):
        return self.aside(node, "note")

    def do_tip(self, node):
        if isinstance(node.parent, (nodes.definition, nodes.list_item)):
            # a titled block cannot be numbered or given a heading inside a list
            out = self.blocks(node.children)
            lead = E("alert", "Tip:")
            lead.tail, out[0].text = " " + (out[0].text or ""), None
            out[0].insert(0, lead)
            return out
        return self.aside(node, "note", "Tip")

    def do_caution(self, node):
        return self.aside(node, "warning")

    def do_admonition(self, node):
        return self.aside(node, "assemblage", node["arg"])

    def do_sidebar(self, node):
        return self.aside(node, "aside", node["arg"].replace("*", ""))

    def do_rst_class(self, node):
        if node["arg"] != "blockquote":
            raise NotImplementedError(f"{self.rel}: rst-class {node['arg']}")
        return self.on_block_quote(node) if node.children else []

    def do_image(self, node):
        alt = " ".join(node["opts"].get("alt", "").split())
        picture = self.picture(node["arg"], alt, node["opts"].get("width", ""))
        if "xkcd.com" not in node["arg"]:
            return [picture]
        number, title = XKCD[node["arg"].rsplit("/", 1)[1]]
        license_url = "https://creativecommons.org/licenses/by-nc/2.5/"
        credit = E("p", "Comic: ", E("q", title), " by Randall Munroe, ",
                   E("url", f"xkcd.com/{number}", href=f"https://xkcd.com/{number}/", visual=f"xkcd.com/{number}"),
                   ", licensed under ",
                   E("url", "CC BY-NC 2.5", href=license_url, visual=license_url[8:-1]), ".")  # fmt: skip
        return [picture, credit]

    def picture(self, src, alt, width):
        if src in REMOTE:
            rel = REMOTE[src]
            file = ROOT / "pretext" / "assets" / rel
        elif "_static/" in src:
            rel = static(src.rsplit("/", 1)[1])
            file = ASSETS / rel
        else:
            file = (self.path.parent / src).resolve()
            rel = str(file.relative_to(SRC))
            (ASSETS / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, ASSETS / rel)
        if width.endswith("%"):
            percent = int(width[:-1])
        else:
            pixels = int(re.sub(r"\D", "", width)) if width else Image.open(file).width
            percent = max(10, min(100, round(pixels / 7)))  # the text is ~700px wide
        img = E("image", source=rel, width=f"{percent}%")
        alt = alt or NEW_ALT.get(rel, "")
        if not alt:
            self.warn(f"image without alternative text: {src}")
        elif len(alt) <= 125:
            img.append(E("shortdescription", alt))
        else:
            if rel not in SHORT_ALT:
                self.warn(f"long alternative text needs an entry in SHORT_ALT: {rel}")
            img.append(E("shortdescription", SHORT_ALT.get(rel, "")))
            img.append(E("description", E("p", *typography(alt))))
        return img

    def do_youtube(self, node):
        return [E("video", label=node["opts"].get("divid") or "yt-" + node["arg"],
                  youtube=node["arg"], width="80%")]  # fmt: skip

    def do_sourcecode(self, node):
        lang = node["arg"] or "python"
        return [E("program", E("code", code_text(node["lines"])), language=lang,
                  line_numbers="yes" if "linenos" in node["opts"] else None)]  # fmt: skip

    do_code_block = do_code = do_sourcecode

    def do_glossary(self, node):
        return self.block(next(k for k in node.children if isinstance(k, nodes.definition_list)))

    # ---- directives: interactives

    def practice(self, node):
        """Runestone's practice-tool settings have no markup, so keep them as a comment."""
        opts = node["opts"]
        keep = [f"{k}: {' '.join(opts[k].split())}" for k in ("practice", "topics", "tags") if k in opts]
        return [ET.Comment(" " + "; ".join(keep).replace("--", "-") + " ")] if keep else []

    def do_activecode(self, node):
        opts, name = node["opts"], node["arg"]
        known = {"language", "autograde", "chatcodes", "practice", "topics", "tags", "nocanvas",
                 "include", "nocodelens", "optional", "available_files", "hidecode", "timelimit", "nopre"}  # fmt: skip
        for key in [k for k in opts if k.startswith("tour_") or k in ("tie", "optional")]:
            what = {"tie": "link to another activecode", "optional": "optional flag"}.get(key, "audio tour")
            self.drop(node, f"`{name}`: {what} (`:{key}:`)")
            known.add(key)
        if set(opts) - known:
            self.warn(f"{name}: options not converted: {sorted(set(opts) - known)}")
        code, tests = node["code"], []
        cut = split_at(code, r"====+\s*$")
        if cut is not None:
            code, tests = code[:cut], code[cut + 1 :]
        listed = [f.strip() for f in opts.get("include", "").split(",") if f.strip()]
        prog = E(
            "program",
            E("code", code_text(code)),
            E("tests", code_text(tests)) if any(t.strip() for t in tests) else None,
            interactive="activecode",
            language=opts.get("language") or "python",
            codelens="no" if "nocodelens" in opts else None,
            hidecode="yes" if "hidecode" in opts else None,
            chatcodes="yes" if "chatcodes" in opts else None,
            timelimit=opts.get("timelimit"),
            datafile=opts.get("available_files"),
            include=", ".join(ident(i) for i in listed) or None,
        )
        prose = self.statement(node.children)
        if prose:
            el = E("exercise", E("statement", *prose), prog, label=name)
        else:
            el = prog
            el.set("label", name)
        if name in INCLUDED:
            el.set(XML + "id", ident(name))
        return self.practice(node) + [el]

    do_actex = do_activecode

    def do_codelens(self, node):
        opts, check = node["opts"], None
        if "question" in opts:
            check = E("checkpoint", E("prompt", *typography(opts["question"])),
                      E("feedback", *typography(opts["feedback"])),
                      line=opts["breakline"], answer_variable=opts["correct"])  # fmt: skip
        elif set(opts) - {"python", "showoutput"}:
            raise NotImplementedError(f"{self.rel}: options of codelens {node['arg']}")
        return [E("program", E("code", code_text(node["lines"])), check, label=node["arg"],
                  interactive="codelens", language="python")]  # fmt: skip

    def statement(self, node_list):
        saved, self.strong = self.strong, "alert"
        out = self.blocks(node_list)
        self.strong = saved
        for el in out:  # only simple blocks are allowed in a statement
            if el.tag in ("note", "warning"):
                el.tag = "aside"
        return out

    def option(self, text):
        """The text of an answer or its feedback, which is HTML with RST roles."""
        text = " ".join(text.split())
        text = re.sub(r"</?code>", "``", text)
        m = re.fullmatch(r'<img src="([^"]+)" alt="([^"]+)">', text)
        if m:
            return self.picture(m[1], " ".join(m[2].split()), "")
        if re.search(r"<\w+ ", text):
            raise NotImplementedError(f"{self.rel}: HTML in an answer: {text[:60]}")
        text = html.unescape(text).replace("\\", "\\\\")
        text = re.sub(r"^- ", "", text)
        # parse as the inside of a paragraph, whatever its first characters look like
        doc = publish_doctree("X\\ " + text, settings_overrides=SETTINGS | {"report_level": 5})
        para = doc.children[0]
        if not isinstance(para, nodes.paragraph):
            return E("p", *typography(text))
        first = para.children[0]
        rest = first.astext()[1:]
        para.replace(first, nodes.Text(rest)) if rest else para.remove(first)
        saved, self.strong = self.strong, "alert"
        el = self.p(para)
        self.strong = saved
        return el

    def do_mchoice(self, node):
        opts = node["opts"]
        if "correct" not in opts:
            return self.mchoice_list(node)
        right = set(re.findall(r"[a-e]", opts["correct"].lower()))
        choices = E("choices", multiple_correct="yes" if "multiple_answers" in opts else None)
        for letter in "abcde":
            if f"answer_{letter}" not in opts:
                continue
            choice = E("choice", E("statement", self.option(opts[f"answer_{letter}"])),
                       correct="yes" if letter in right else None)  # fmt: skip
            if opts.get(f"feedback_{letter}", "").strip():
                choice.append(E("feedback", self.option(opts[f"feedback_{letter}"])))
            choices.append(choice)
        if len(choices.findall("choice[@correct]")) != len(right):
            self.warn(f"{node['arg']}: correct answer does not match the choices")
        return self.practice(node) + [
            E("exercise", E("statement", *self.statement(node.children)), choices, label=node["arg"])
        ]

    def mchoice_list(self, node):
        """The newer syntax: a list of answers, each with a nested list (+ right, - wrong) of feedback."""
        choices = E("choices")
        answers = node.children[-1]
        for item in answers.children:
            feedback = item.children[-1]
            right = feedback["bullet"] == "+"
            choices.append(E("choice", E("statement", *self.statement(item.children[:-1])),
                             E("feedback", *self.statement(feedback.children[0].children)),
                             correct="yes" if right else None))  # fmt: skip
        assert len(choices.findall("choice[@correct]")) == 1
        return self.practice(node) + [
            E("exercise", E("statement", *self.statement(node.children[:-1])), choices, label=node["arg"])
        ]

    def do_fillintheblank(self, node):
        name, blanks = node["arg"], [item.children[0] for item in node.children[-1].children]
        body = self.statement(node.children[:-1])
        fills = [f for b in body for f in b.iter("fillin")]
        for _ in blanks[len(fills) :]:  # as Runestone does: the rest go at the end
            if body[-1].tag != "p":
                body.append(E("p"))
            if len(body[-1]) or body[-1].text:
                add(body[-1], " ")
            fills.append(E("fillin"))
            body[-1].append(fills[-1])
        evaluation = E("evaluation")
        for k, (fill, fields) in enumerate(zip(fills, blanks, strict=True)):
            evaluate = E("evaluate")
            for n, field in enumerate(fields.children):
                pattern = field.children[0].rawsource
                last = n == len(fields.children) - 1
                try:
                    float(pattern)
                    compare = E("numcmp", value=pattern)
                except ValueError:
                    assert not last or pattern in ("x", ".*"), pattern
                    pattern = ".*" if last else pattern.replace(" ", r"\s+")
                    compare = E("strcmp", pattern, case="insensitive" if "casei" in node["opts"] else None)
                if n == 0:
                    fill.set("mode", "number" if compare.tag == "numcmp" else "string")
                    answer = BLANK_ANSWERS[name][k] if name in BLANK_ANSWERS else pattern
                    if compare.tag == "numcmp" or name in BLANK_ANSWERS or re.fullmatch(r"\w+", pattern):
                        fill.set("answer", answer)
                evaluate.append(E("test", compare, E("feedback", *self.statement(field.children[1].children)),
                                  correct="yes" if n == 0 else None))  # fmt: skip
            evaluation.append(evaluate)
        return self.practice(node) + [E("exercise", E("statement", *body), evaluation, label=name)]

    def do_dragndrop(self, node):
        opts = node["opts"]
        cards = E("cardsort")
        for i in range(1, 30):
            if f"match_{i}" in opts:
                left, right = opts[f"match_{i}"].split("|||")
                cards.append(E("match", E("premise", *typography(left)), E("response", *typography(right))))
        feedback = E("feedback", E("p", *typography(opts["feedback"]))) if "feedback" in opts else None
        return [E("exercise", E("statement", *self.statement(node.children)), feedback, cards, label=node["arg"])]

    def do_parsonsprob(self, node):
        chunks, solution = [[]], []
        for line in node["code"]:
            if re.match(r"\s*=====+\s*$", line):
                chunks.append([])
            elif line.strip():
                chunks[-1].append(line)
        for chunk in chunks:
            if not any("#distractor" in ln or "#paired" in ln for ln in chunk):
                solution += chunk
        try:
            ast.parse("\n".join(solution))
            natural = False
        except SyntaxError:
            natural = not any(re.search(r"[=(]", ln) for ln in solution)
        if natural:
            self.warn(f"{node['arg']}: Parsons blocks are not Python, treated as natural language")
        blocks = E("blocks")
        for chunk in chunks:
            if any("#paired" in ln for ln in chunk):
                raise NotImplementedError(f"{self.rel}: paired distractor in {node['arg']}")
            wrong = any("#distractor" in ln for ln in chunk)
            chunk = [re.sub(r"\s*#distractor.*", "", ln) for ln in chunk]
            block = E("block", correct="no" if wrong else None)
            if natural:
                block.append(E("p", *typography(" ".join(ln.strip() for ln in chunk))))
            else:
                for line in chunk:
                    block.append(E("cline", line.rstrip()))
            blocks.append(block)
        return self.practice(node) + [
            E("exercise", E("statement", *self.statement(node.children)), blocks, label=node["arg"],
              language="natural" if natural else "python",
              indentation="hide" if not natural and "noindent" not in node["opts"] else None)
        ]  # fmt: skip

    def do_poll(self, node):
        if "scale" in node["opts"]:
            return [E("query", E("statement", *self.statement(node.children)), label=node["arg"],
                      scale=node["opts"]["scale"])]  # fmt: skip
        choices = E("choices")
        for i in range(1, 20):
            if f"option_{i}" in node["opts"]:
                choices.append(E("choice", self.option(node["opts"][f"option_{i}"])))
        return [E("query", E("statement", *self.statement(node.children)), choices, label=node["arg"])]

    def do_shortanswer(self, node):
        return [E("exercise", E("statement", *self.statement(node.children)), E("response"), label=node["arg"])]

    def do_showeval(self, node):
        cut = split_at(node["lines"], r"~~~~+\s*$")
        before = [ln for ln in node["lines"][:cut] if ln.strip()]
        steps = [ln.strip() for ln in node["lines"][cut + 1 :] if ln.strip()]
        out = []
        if before and re.match(r"[A-Z][a-z]+ [a-z]+ [a-z]+ ", before[0]):  # a sentence, not code
            out.append(E("p", *typography(" ".join(before))))
            before = []
        X = "{%s}" % XHTML
        slate = ET.Element("slate", surface="html", nsmap={"xhtml": XHTML})

        def x(tag, text=None, **attrs):
            el = ET.SubElement(slate, X + tag, {k.rstrip("_"): v for k, v in attrs.items()})
            el.text = text

        x("style", ".showEval, .previousStep, pre { font-family: monospace; font-size: 1.1em; } "
                   ".showEval span { vertical-align: text-top; white-space: pre; }")  # fmt: skip
        x("button", "Next Step", id="nextStep")
        x("button", "Reset", id="reset")
        if before:
            x("pre", "\n".join(html.unescape(ln).replace("\xa0", " ") for ln in before))
        x("div", None, id="showeval")
        esc = [html.escape(html.unescape(s), quote=False) for s in steps]
        trace = "true" if node["opts"].get("trace_mode", "").strip().lower() == "true" else "false"
        x("script", "\ndocument.addEventListener(\"DOMContentLoaded\", function() {\n"
                    "  const steps = " + json.dumps(esc, indent=4, ensure_ascii=False) + ";\n"
                    f"  s = new SHOWEVAL.ShowEval(document.querySelector('#showeval'), steps, {trace});\n"
                    "});\n")  # fmt: skip
        height = 90 + 28 * (len(steps) + len(before) + 1)
        out.append(E("interactive", slate, label=node["arg"], platform="javascript", width="100%",
                     aspect=f"700:{height}",
                     source="https://runestone.academy/cdn/runestone/showEval-0.10.0.js"))  # fmt: skip
        return out

    # ---- exercises assembled from a "question" with tabs

    def do_question(self, node):
        el = self.make_exercise(node.children)
        if el is None:
            return []
        el.set(XML + "id", ident(node["arg"]))
        # attributes in the usual order
        for key in [k for k in el.attrib if not k.startswith(XML)]:
            el.set(key, el.attrib.pop(key))
        return [el]

    def do_tabbed(self, node):
        el = self.make_exercise([node])
        return [el] if el is not None else []

    def make_exercise(self, node_list):
        parts = {"question": [], "answer": [], "tip": []}
        for node in node_list:
            if isinstance(node, rs) and node["kind"] == "tabbed":
                for tab in node.children:
                    title = tab["arg"].strip().lower()
                    where = {"question": "question", "answer": "answer", "solution": "answer",
                             "discussion": "answer", "tip": "tip"}[title]  # fmt: skip
                    parts[where].extend(tab.children)
            else:
                parts["question"].append(node)
        body = self.statement(parts["question"])
        comments = [b for b in body if b.tag is ET.Comment]
        body = [b for b in body if b.tag is not ET.Comment]
        if not body:
            return None
        inner = [b for b in body if b.tag == "exercise"]
        programs = [b for b in body if b.tag == "program" and b.get("interactive") == "activecode"]
        if len(inner) == 1 and body[-1] is inner[0]:
            el = inner[0]
            for k, b in enumerate(body[:-1]):
                el.find("statement").insert(k, b)
        elif not inner and len(programs) == 1 and body[-1] is programs[0] and len(body) > 1:
            prog = programs[0]
            el = E("exercise", E("statement", *body[:-1]), prog, label=prog.attrib.pop("label"))
        elif not inner:
            el = E("exercise", E("statement", *body))
        else:
            raise NotImplementedError(f"{self.rel}: several exercises in one question")
        for k, c in enumerate(comments):
            el.insert(k, c)
        for tag, key in (("hint", "tip"), ("solution", "answer")):
            content = []
            for b in self.statement(parts[key]):
                if b.tag == "exercise":  # an answer with its own prompt
                    prog = b.find("program")
                    prog.set("label", b.get("label"))
                    content += [*b.find("statement"), prog]
                elif b.tag is not ET.Comment:
                    content.append(b)
            if content:
                el.append(E(tag, *content))
        return el

    # ---- divisions

    LEVELS = ["section", "subsection", "subsubsection"]
    APPENDIX = ["appendix", "section", "subsection"]

    def division(self, node, level, xmlid, extra_subs=(), lead=()):
        title = node.next_node(nodes.title)
        el = E(self.LEVELS[level], self.p(title, "title"), xmlid=xmlid)
        early, self.pending_idx = self.pending_idx, []
        body = [n for n in [*lead, *node.children] if not isinstance(n, (nodes.section, nodes.title))]
        # index entries at the very start describe the whole division
        while body and (isinstance(body[0], (nodes.target, nodes.comment)) or
                        isinstance(body[0], rs) and body[0]["kind"] in ("index", "qnum")):  # fmt: skip
            first = body.pop(0)
            add(el, self.block(first)) if not isinstance(first, rs) else self.block(first)
        early += self.pending_idx
        self.pending_idx = []
        blocks = self.blocks(body)
        early += self.pending_idx  # nothing came after these
        self.pending_idx = []
        for k, idx in enumerate(early):
            el.insert(1 + k, idx)
        subs = []
        for sub in [n for n in node.children if isinstance(n, nodes.section)] + list(extra_subs):
            sub_id = f"{self.id}-{slug(sub.next_node(nodes.title).astext())}"
            while sub_id in self.used_ids:
                sub_id += "-again"
            self.used_ids.add(sub_id)
            for name in sub["names"] + sub["ids"]:
                self.labels.setdefault(name, sub_id)
            new = self.division(sub, level + 1, sub_id)
            if new is not None:
                subs.append(new)
        real = [b for b in blocks if b.tag is not ET.Comment]
        if not real and not subs:
            return None  # only a dropped template
        if subs and any(b.tag == "exercise" for b in real):
            # PreTeXt 2.60 does not render an exercise in the introduction of a division, so
            # there is none: titled paragraphs, unlike subsections, may follow any block
            add(el, blocks)
            for sub in subs:
                add(el, self.as_paragraphs(sub))
            return el
        if subs and real:
            el.append(E("introduction", *blocks))
        else:
            add(el, blocks)
        add(el, subs)
        return el

    def as_paragraphs(self, sub):
        """A subsection and its own subdivisions, as one flat list."""
        sub.tag = "paragraphs"
        out = [sub]
        for child in list(sub):
            if child.tag == "introduction":
                for k, c in enumerate(list(child)):
                    sub.insert(sub.index(child), c)
                sub.remove(child)
            elif child.tag in self.LEVELS:
                sub.remove(child)
                out += self.as_paragraphs(child)
        return out

    def convert(self, extra_subs=()):
        doc = parse(self.path)
        tops = [n for n in doc.children if isinstance(n, nodes.section)]
        lead = []
        for n in doc.children:
            if isinstance(n, nodes.section):
                break
            lead.append(n)
        for n in lead:
            if isinstance(n, rs) and n["kind"] in ("index", "qnum", "shortname", "description"):
                self.block(n)
        lead = [n for n in lead if not (isinstance(n, rs) and n["kind"] in ("index", "qnum", "shortname", "description"))]
        el = self.division(tops[0], 0, self.id, extra_subs=[*tops[1:], *extra_subs], lead=lead)
        if el is None:
            return None
        self.finish(el)
        el.set("label", self.id)  # Runestone records divisions by label
        return el

    def finish(self, el):
        title = "".join(el.find("title").itertext())
        if title == "Glossary":
            self.to_glossary(el)
        elif title == "Exercises" and not el.findall("subsection"):
            self.to_exercises(el)

    def to_glossary(self, el):
        el.tag = "glossary"
        for p in el.findall("p"):
            for li in p.iterfind("dl/li"):
                li.tag = "gi"
                el.append(li)
            el.remove(p)

    def to_exercises(self, el):
        el.tag = "exercises"
        intro, outro = E("introduction"), E("conclusion")
        comments = []
        for child in list(el):
            if child.tag in ("title", "idx"):
                continue
            if child.tag is ET.Comment:
                comments.append(child)
            elif child.tag == "exercise":
                for k, c in enumerate(comments):
                    child.insert(k, c)
                comments = []
            elif child.tag == "program":
                ex = E("exercise", E("statement", ET.fromstring(ET.tostring(child))))
                el.replace(child, ex)
            elif el.index(child) <= 1 + len(el.findall("idx")):
                intro.append(child)
            else:
                outro.append(child)
        if len(intro):
            el.insert(1 + len(el.findall("idx")), intro)
        if len(outro):
            assert not outro.getnext() and all(c.tag == "datafile" for c in outro), self.rel
            el.append(outro)


# ------------------------------------------------------------- serialization

INLINE = {"p", "title", "cell", "shortdescription", "idx", "h", "caption", "cline", "personname", "premise", "response", "prompt", "fn"}
CODE = {"code", "tests", "pre", "strcmp"}
WIDTH = 80
NBSP = "\ue000"  # stands for a space that must not become a line break


def esc(text, attr=False):
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return text.replace('"', "&quot;").replace("\n", "&#10;") if attr else text


def start(el, end=""):
    out = "<" + qname(el)
    for prefix, uri in el.nsmap.items():
        parent = el.getparent()
        if prefix and (parent is None or prefix not in parent.nsmap):
            out += f' xmlns:{prefix}="{uri}"'
    for key, value in el.attrib.items():
        key = key.replace(XML, "xml:")
        out += f' {key}="{esc(value, True)}"'
    return out + end + ">"


def qname(el):
    q = ET.QName(el)
    return f"{el.prefix}:{q.localname}" if el.prefix else q.localname


def inline_xml(el):
    """The content of an element as one string, unbreakable inside code."""
    solid = ET.QName(el).localname in ("c", "m", "cline")
    keep = (lambda s: esc(s).replace(" ", NBSP)) if solid else esc
    out = keep(el.text or "")
    for kid in el:
        if kid.tag is ET.Comment:
            out += f"<!--{kid.text}-->"
        elif len(kid) or kid.text:
            out += start(kid).replace(" ", NBSP) + inline_xml(kid) + f"</{qname(kid)}>"
        else:
            out += start(kid, NBSP + "/").replace(" ", NBSP)
        out += keep(kid.tail or "")
    return out


def fill(text, pad):
    lines, line = [], ""
    for word in text.split():
        if line and len(pad) + len(line) + 1 + len(word) > WIDTH:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}" if line else word
    if line:
        lines.append(line)
    return "".join(f"{pad}{ln}\n" for ln in lines).replace(NBSP, " ")


def write(el, depth=0):
    pad = "  " * depth
    if el.tag is ET.Comment:
        return f"{pad}<!--{el.text}-->\n"
    if not len(el) and not el.text:
        return f"{pad}{start(el, ' /')}\n"
    name = ET.QName(el).localname
    close = f"</{qname(el)}>\n"
    if name in CODE or el.prefix == "xhtml":
        return pad + start(el) + esc(el.text or "") + close
    has_list = any(k.tag in ("ol", "ul", "dl") for k in el)
    loose = "".join([el.text or "", *[k.tail or "" for k in el]]).strip()
    assert not (loose and has_list), f"text beside a list in {name}"
    if (name in INLINE or loose) and not has_list:
        text = inline_xml(el)
        one = f"{pad}{start(el)}{text.strip()}{close}".replace(NBSP, " ")
        if name == "cline" or len(one) <= WIDTH + 1 and name != "p" or name in ("title", "shortdescription", "h", "idx"):
            return one if name != "cline" else f"{pad}{start(el)}{text}{close}".replace(NBSP, " ")
        idx = [k for k in el if k.tag == "idx"] if name == "p" else []
        return f"{pad}{start(el)}\n{fill(text, pad + '  ')}{pad}{close}"
    return pad + start(el) + "\n" + "".join(write(k, depth + 1) for k in el) + pad + close


def separate(text):
    """A blank line between sibling blocks, as in the other converted books."""
    out, lines, verbatim = [], text.split("\n"), False
    blocky = r"(p|exercise|program|note|warning|aside|assemblage|video|image|interactive|subsection|subsubsection|section|introduction|pre|tabular|blockquote|paragraphs|gi|query|datafile|solution|hint|choices|blocks|evaluation|cardsort|table)\b"
    for i, line in enumerate(lines):
        if not verbatim and out and re.match(rf"\s*(<{blocky}|<!--)", line):
            prev = out[-1]
            level = len(prev) - len(prev.lstrip()) == len(line) - len(line.lstrip())
            if re.search(r"</\w+>$|/>$", prev) and (level or prev == "</pre>"):
                out.append("")
        if re.search(r"<(code|tests|pre|xhtml:script|xhtml:pre)[ >]", line) and not re.search(r"</(code|tests|pre|xhtml:script|xhtml:pre)>", line):
            verbatim = True
        elif re.search(r"</(code|tests|pre|xhtml:script|xhtml:pre)>", line):
            verbatim = False
        out.append(line)
    return "\n".join(out)


def save(el, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = '<?xml version="1.0" encoding="UTF-8"?>\n\n' + separate(write(el))
    ET.fromstring(text.encode())  # must be well-formed
    path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------- whole book


def chapters():
    text = (SRC / "index.rst").read_text(encoding="utf-8")
    return re.findall(r"^\s+(\w+)/toctree\.rst", text, re.M)


def chapter_pages(chapter):
    text = (SRC / chapter / "toctree.rst").read_text(encoding="utf-8")
    return [SRC / chapter / n for n in re.findall(r"^\s+(\S+\.rst)\s*$", text, re.M)]


def page_ids():
    """File names serve as ids; one used in several chapters is prefixed."""
    pages = [p for c in chapters() for p in chapter_pages(c)]
    names = [p.stem.lower() for p in pages]
    return {p: ident(p.stem if names.count(p.stem.lower()) == 1 else f"{p.parent.name}-{p.stem}") for p in pages}


PAGE_IDS = page_ids()


def collect_labels(ids):
    """RST labels -> xml:id of the page or subsection they stand before."""
    labels = {}
    for page, page_id in ids.items():
        lines = page.read_text(encoding="utf-8").split("\n")
        heads = [i for i in range(1, len(lines)) if re.match(r"([=\-~^:`#*+])\1{2,}\s*$", lines[i]) and lines[i - 1].strip() and not lines[i - 1].startswith(" ")]
        for i, line in enumerate(lines):
            m = re.match(r"\.\. _([^:]+):\s*$", line)
            if not m:
                continue
            after = [h for h in heads if h > i]
            nearby = after and all(re.match(r"\s*$|\.\. |\s+\S", ln) for ln in lines[i + 1 : after[0] - 1])
            if nearby and after[0] != heads[0]:
                labels[m[1].lower()] = f"{page_id}-{slug(lines[after[0] - 1])}"
            else:
                labels[m[1].lower()] = page_id
    return labels


def find_included():
    found = set()
    for path in SRC.glob("*/*.rst"):
        for m in re.finditer(r"^\s+:include:(.*)$", path.read_text(encoding="utf-8"), re.M):
            found |= {i.strip() for i in m[1].split(",")}
    return found


INCLUDED = find_included()


def lend_files(el, path):
    """A program that reads a file shown on another page gets a hidden copy of it."""
    if path.stem != "ReadingCSVFiles":
        return
    source = (SRC / "Files" / "ReadingaFile.rst").read_text(encoding="utf-8")
    body = re.search(r"\.\. datafile:: olympics\.txt\n\n((?:    .*\n)+)", source)[1]
    lines = "".join(ln[4:] + "\n" for ln in body.rstrip("\n").split("\n"))
    program = next(p for p in el.iter("program") if p.get("label") == "ac9_13_1")
    copy = E("datafile", E("pre", "\n" + lines), label=f"{path.stem}-olympics-txt", filename="olympics.txt", hide="yes")
    program.addprevious(copy)


def convert_chapter(chapter, ids, labels):
    text = (SRC / chapter / "toctree.rst").read_text(encoding="utf-8")
    title = re.search(r"^(\S.*)\n[:=]{3,}", text, re.M)[1].strip()
    root = ET.Element("chapter", nsmap={"xi": XI})
    root.set(XML + "id", ident(chapter))
    root.set("label", ident(chapter))
    root.append(E("title", *typography(title)))
    count = 0
    for path in chapter_pages(chapter):
        page = Page(path, ids[path], labels)
        el = page.convert(extra_subs=project_list() if path.stem == "IntroProjects" else ())
        if el is None or page.rel in EMPTY_PAGES:
            dropped.append((page.rel, 0, "the whole page, which held only contributed exercises"))
            continue
        inc = ET.SubElement(root, f"{{{XI}}}include")
        inc.set("href", f"./{path.stem}.ptx")
        lend_files(el, path)
        save(el, OUT / chapter / f"{path.stem}.ptx")
        count += 1
    save(root, OUT / chapter / "toctree.ptx")
    print(f"{chapter}: {count} pages")


def project_list():
    """The table of projects, which the RST book shows on its index page."""
    doc = parse(SRC / "index.rst")
    found = [s for s in doc.findall(nodes.section) if s.next_node(nodes.title).astext() == "Project List"]
    assert len(found) == 1
    return found


def convert_front(labels):
    """The prefaces: "About this Course" from the index page, Foreword, Preface."""
    folder = SRC / "FrontBackMatter"
    about = Page(SRC / "index.rst", "about", labels)
    node = next(n for n in parse(about.path).findall(rs) if n["kind"] == "reveal")
    el = E("preface", E("title", node["opts"]["showtitle"]), *about.blocks(node.children), xmlid="about")
    save(el, OUT / "FrontBackMatter" / "about.ptx")
    for name in ("foreword", "preface"):
        el = Page(folder / f"{name}.rst", name, labels).convert()
        del el.attrib["label"]
        el.tag = "preface"
        intro = el.find("introduction")
        if intro is not None:
            for k, child in enumerate(list(intro)):
                el.insert(el.index(intro), child)
            el.remove(intro)
        for sub in el.findall("subsection"):
            sub.tag = "paragraphs"
        save(el, OUT / "FrontBackMatter" / f"{name}.ptx")
    for name in ("contrib", "fdl-1.3"):
        page = Page(folder / f"{name}.rst", ident(name), labels)
        page.LEVELS = Page.APPENDIX
        save(page.convert(), OUT / "FrontBackMatter" / f"{name}.ptx")
    print("front matter: 3 pages, back matter: 2 pages")


def write_dropped(done):
    path = ROOT / "tools" / "dropped.md"
    old = path.read_text(encoding="utf-8").split("\n") if path.exists() else []
    rows = [ln for ln in old if ln.startswith("- `") and ln[3:].split("/")[0] not in done]
    rows += [f"- `{f}` line {n}: {what}" for f, n, what in dropped]
    path.write_text(
        "# RST content with no place in the PreTeXt book\n\n"
        "Written by `tools/rst2ptx.py`. Everything here is still in `_sources/`.\n\n"
        + "\n".join(sorted(rows, key=lambda r: (r.split(" line ")[0], int(re.search(r"line (\d+)", r)[1]))))
        + "\n",
        encoding="utf-8",
    )


def main():
    wanted = sys.argv[1:] or sys.exit(__doc__)
    ids = page_ids()
    labels = collect_labels(ids)
    for chapter in wanted:
        if chapter == "FrontBackMatter":
            convert_front(labels)
        else:
            convert_chapter(chapter, ids, labels)
    write_dropped(set(wanted))
    for message in problems:
        print("  !", message)


if __name__ == "__main__":
    main()
