#!/usr/bin/env python3
"""Check that every interactive of the PreTeXt source is alive in a built book.

    tools/check_build.py output/web
    tools/check_build.py output/runestone

Validation cannot tell: PreTeXt 2.60 accepts, for example, an exercise inside the
<introduction> of a section, and then shows the reader nothing at all.
Short answer questions are only interactive in the Runestone build.
"""

import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KINDS = ("evaluation", "cardsort", "blocks", "choices", "response", "program")


def built_ids(folder):
    found = set()
    for page in Path(folder).glob("*.html"):
        for tag in re.findall(r"<[^>]*data-component=[^>]*>|<[^>]*class=\"pytutorVisualizer[^>]*>", page.read_text(encoding="utf-8")):
            found |= {re.sub(r"^(rs-|fopp__)", "", i) for i in re.findall(r"\bid=\"([^\"]+)\"", tag)}
    return found


def main():
    folder = sys.argv[1] if len(sys.argv) > 1 else sys.exit(__doc__)
    ids, seen, lost = built_ids(folder), Counter(), []
    for file in sorted((ROOT / "pretext").glob("*/*.ptx")):
        for el in ET.parse(file).iter():
            name, kind = el.get("label"), None
            if el.tag == "exercise":
                kind = next((k for k in KINDS if el.find(k) is not None), None)
            elif el.tag in ("query", "datafile") or el.tag == "program" and el.get("interactive"):
                kind = el.get("interactive") or el.tag
            if name and kind and not (kind == "response" and "runestone" not in folder):
                seen[kind] += 1
                if name not in ids:
                    lost.append(f"{file.parent.name}/{file.stem}: {kind} {name}")
    print("\n".join(lost))
    print(f"{sum(seen.values())} interactives checked, {len(lost)} missing:", dict(seen))
    sys.exit(bool(lost))


if __name__ == "__main__":
    main()
