"""Understand the plain-English parts of a search: file types and dates.

"the PDF with the rent agreement from last March"
  -> kinds={'pdf'}, dates=March 1-31 of the most recent past March, text="rent agreement"
"""
from __future__ import annotations

import calendar
import datetime as dt
import re
from dataclasses import dataclass, field

MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
MONTHS["sept"] = 9
MONTH_RE = "|".join(sorted(MONTHS, key=len, reverse=True))

TYPE_WORDS = {
    "pdf": "pdf", "pdfs": "pdf",
    "photo": "image", "photos": "image", "picture": "image", "pictures": "image", "pic": "image", "pics": "image",
    "image": "image", "images": "image", "screenshot": "image", "screenshots": "image", "screen shot": "image",
    "jpg": "image", "jpeg": "image", "png": "image", "snapshot": "image",
    "word document": "doc", "word doc": "doc", "word file": "doc", "docx": "doc",
    "spreadsheet": "sheet", "spreadsheets": "sheet", "excel": "sheet", "xlsx": "sheet", "csv": "sheet",
    "sheet": "sheet", "workbook": "sheet",
    "presentation": "slides", "presentations": "slides", "slides": "slides", "slide deck": "slides",
    "deck": "slides", "powerpoint": "slides", "pptx": "slides", "ppt": "slides",
    "text file": "text", "txt": "text", "markdown": "text",
}
TYPE_RE = "|".join(sorted((re.escape(k) for k in TYPE_WORDS), key=len, reverse=True))

STOP = set("""a an the and or of in on at to for from by with without about into onto my our your their his her its
this that these those it is was were be been some any all which what where when who whom whose there here
find show get give open search look looking locate me i we you file files thing stuff one ones called named
had has have having containing contains contain mentioning mention mentions saying says regarding re
taken made created saved sent received downloaded wrote written last ago
may might could would should can think remember somewhere someone something kind sort just like""".split())


@dataclass
class Query:
    raw: str
    text: str = ""                       # what the files should be about (dates/types removed)
    keywords: list[str] = field(default_factory=list)
    kinds: set[str] = field(default_factory=set)
    start: dt.datetime | None = None
    end: dt.datetime | None = None       # exclusive
    date_label: str = ""
    screenshot: bool = False
    soft_kinds: set[str] = field(default_factory=set)   # hinted, not required ("sketch" -> probably an image)

    @property
    def has_filters(self) -> bool:
        return bool(self.kinds or self.start)


def _month_range(year: int, month: int):
    s = dt.datetime(year, month, 1)
    e = dt.datetime(year + (month == 12), month % 12 + 1, 1)
    return s, e


def parse(raw: str, now: dt.datetime | None = None) -> Query:
    now = now or dt.datetime.now()
    q = Query(raw=raw)
    s = " " + raw.lower().strip() + " "
    s = s.replace("’", "'")

    def cut(m):
        nonlocal s
        s = s[:m.start()] + " " + s[m.end():]

    # ---- dates (most specific patterns first)
    today = dt.datetime(now.year, now.month, now.day)
    rules = [
        (r"\b(?:from |in |on |during )?(?:(last|this|past) )?(" + MONTH_RE + r")\.?(?: (?:of )?(\d{4}))?\b", "month"),
        (r"\b(?:from |in |during )?(?:the )?(last|past) (\d+|a|one|two|three|few|couple of) (day|week|month|year)s?\b", "lastn"),
        (r"\b(\d+|a|one|two|three) (day|week|month|year)s? ago\b", "ago"),
        (r"\b(?:from |in |during )?(today|yesterday|this week|last week|past week|this month|last month|past month|"
         r"this year|last year|past year|recently|recent|latest|newest)\b", "word"),
        (r"\b(?:from |in |during )?((?:19|20)\d{2})\b", "year"),
    ]
    nums = {"a": 1, "one": 1, "two": 2, "three": 3, "few": 3, "couple of": 2}
    for pat, kind in rules:
        m = re.search(pat, s)
        if not m:
            continue
        if kind == "month":
            rel, mon, year = m.group(1), MONTHS[m.group(2)], m.group(3)
            word = m.group(2)
            # "may" / "march" are also ordinary words: only treat them as months with a cue
            if word in ("may", "march", "jan", "mar", "dec", "sep", "aug", "jun", "jul") and not (rel or year or re.search(
                    r"\b(?:from|in|during|on|of)\s+" + word + r"\b", s)):
                continue
            if year:
                y = int(year)
            elif rel == "this":
                y = now.year
            elif rel in ("last", "past"):
                y = now.year if mon < now.month else now.year - 1
            else:
                y = now.year if mon <= now.month else now.year - 1
            q.start, q.end = _month_range(y, mon)
            q.date_label = f"{calendar.month_name[mon]} {y}"
        elif kind == "lastn":
            n = nums.get(m.group(2)) or int(m.group(2))
            q.start, q.end = _ago(today, n, m.group(3)), today + dt.timedelta(days=1)
            q.date_label = f"last {n} {m.group(3)}s"
        elif kind == "ago":
            n = nums.get(m.group(1)) or int(m.group(1))
            centre = _ago(today, n, m.group(2))
            width = {"day": 1, "week": 4, "month": 16, "year": 120}[m.group(2)]
            q.start, q.end = centre - dt.timedelta(days=width), centre + dt.timedelta(days=width + 1)
            q.date_label = f"about {n} {m.group(2)}{'s' if n > 1 else ''} ago"
        elif kind == "word":
            w = m.group(1)
            if w == "today":
                q.start, q.end = today, today + dt.timedelta(days=1)
            elif w == "yesterday":
                q.start, q.end = today - dt.timedelta(days=1), today
            elif w == "this week":
                q.start, q.end = today - dt.timedelta(days=today.weekday()), today + dt.timedelta(days=1)
            elif w in ("last week", "past week"):
                q.start, q.end = today - dt.timedelta(days=today.weekday() + 7), today - dt.timedelta(days=today.weekday())
                if w == "past week":
                    q.start, q.end = today - dt.timedelta(days=7), today + dt.timedelta(days=1)
            elif w == "this month":
                q.start, q.end = _month_range(now.year, now.month)
            elif w == "last month":
                y, mo = (now.year, now.month - 1) if now.month > 1 else (now.year - 1, 12)
                q.start, q.end = _month_range(y, mo)
            elif w == "past month":
                q.start, q.end = today - dt.timedelta(days=31), today + dt.timedelta(days=1)
            elif w == "this year":
                q.start, q.end = dt.datetime(now.year, 1, 1), dt.datetime(now.year + 1, 1, 1)
            elif w in ("last year",):
                q.start, q.end = dt.datetime(now.year - 1, 1, 1), dt.datetime(now.year, 1, 1)
            elif w == "past year":
                q.start, q.end = today - dt.timedelta(days=365), today + dt.timedelta(days=1)
            else:  # recent / latest / newest
                q.start, q.end = today - dt.timedelta(days=30), today + dt.timedelta(days=1)
            q.date_label = w
        elif kind == "year":
            y = int(m.group(1))
            q.start, q.end = dt.datetime(y, 1, 1), dt.datetime(y + 1, 1, 1)
            q.date_label = str(y)
        cut(m)
        break

    # ---- file types
    for m in list(re.finditer(r"\b(" + TYPE_RE + r")\b", s)):
        q.kinds.add(TYPE_WORDS[m.group(1)])
        if "screen" in m.group(1):
            q.screenshot = True
    s = re.sub(r"\b(" + TYPE_RE + r")\b", " ", s)
    s = re.sub(r"\b(scanned|scan) (copy|version)\b", " ", s)

    # ---- hints: words that suggest a type without demanding it
    if re.search(r"\b(sketch\w*|whiteboard|white board|drawing|drawn|handwritten|hand written|selfie|receipt photo|"
                 r"camera|snap)\b", s):
        q.soft_kinds.add("image")

    # ---- what's left is the topic
    words = re.findall(r"[\w][\w'&.-]*", s)
    words = [w.strip(".'-") for w in words]
    q.keywords = [w for w in words if w and w not in STOP and len(w) > 1]
    topic = [w for w in words if w]
    # drop leading/trailing filler but keep inner words ("photo of the whiteboard" -> "whiteboard")
    while topic and topic[0] in STOP:
        topic.pop(0)
    while topic and topic[-1] in STOP:
        topic.pop()
    q.text = " ".join(topic)
    return q


def _ago(today: dt.datetime, n: int, unit: str) -> dt.datetime:
    if unit == "day":
        return today - dt.timedelta(days=n)
    if unit == "week":
        return today - dt.timedelta(weeks=n)
    if unit == "month":
        m = today.month - n
        y = today.year
        while m <= 0:
            m += 12
            y -= 1
        return today.replace(year=y, month=m, day=min(today.day, calendar.monthrange(y, m)[1]))
    return today.replace(year=today.year - n, day=min(today.day, 28) if today.month == 2 else today.day)
