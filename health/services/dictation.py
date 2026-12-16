"""Dictated notes: a spoken account of the day, read into entries for review.

The person talks naturally into a recorder (a Plaud, a phone) and gets a text
transcript. This module reads that transcript, sentence by sentence, with
plain rules: no AI service, nothing leaves the machine. It never saves
anything itself. What it produces is a *proposal*: entries in the same shape
the phone import uses, each carrying the exact words it came from and every
assumption made, plus a list of sentences it could not read and why.

The phone import then does the rest (checks, preview rows, writing, and
re-import detection), under the source label "dictation".

Rules the reader keeps, because they are the app's rules:

* nothing is invented: a food not in the food list, a medication not on file,
  an exercise with no duration, a night with no bedtime are *not understood*,
  with the reason, never guessed;
* every assumption (a time not said, a meal not named) is written on the
  entry so the person sees it before pressing Import;
* "no headache today" is recorded as a headache of 0 out of 10, which is how
  the app stores "recorded as none", not as a headache and not as nothing.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path

from ..domain import parser as P
from . import meds
from . import phone_sync as PS

SOURCE = "dictation"
ORIGIN_NOTE = "from dictation"
TEXT_SUFFIXES = (".txt", ".md", ".srt", ".vtt", ".docx")

# ---------------------------------------------------------------------------
# vocabulary
# ---------------------------------------------------------------------------
SLOT_TIMES = {"breakfast": (8, 0), "brunch": (10, 30), "lunch": (12, 30),
              "snack": (15, 0), "dinner": (18, 30), "supper": (18, 30)}
PART_OF_DAY = [  # (pattern, (h, m), words used in the assumption)
    (r"\bthis morning\b|\bin the morning\b|\bmorning\b", (9, 0), "morning"),
    (r"\bat noon\b|\bnoon\b|\bmidday\b|\blunchtime\b", (12, 0), "noon"),
    (r"\bthis afternoon\b|\bin the afternoon\b|\bafternoon\b", (15, 0), "afternoon"),
    (r"\bbefore bed\b|\bat bedtime\b", (21, 30), "before bed"),
    (r"\bthis evening\b|\bin the evening\b|\bevening\b|\btonight\b", (19, 0), "evening"),
    (r"\bat night\b|\blast night\b", (21, 0), "night"),
]
# "am"/"pm" count only right after a number: "I am having lunch" is not a.m.
PM_HINT = re.compile(r"\b(dinner|supper|evening|tonight|afternoon|night|bed)\b"
                     r"|\d\s*p\.?\s?m\b", re.I)
AM_HINT = re.compile(r"\b(breakfast|morning|woke|wake|got up)\b|\d\s*a\.?\s?m\b", re.I)
#: amounts, not clock times, follow these words: "about 2 oz", "around 1 cup"
UNIT_WORDS = (r"oz|ounces?|cups?|tablespoons?|tbsp|teaspoons?|tsp|grams?|g|kg|kilos?|"
              r"pounds?|lbs?|slices?|pieces?|bowls?|glass(?:es)?|servings?|ml|"
              r"milliliters?|liters?|litres?|cans?|bottles?|mugs?|scoops?|handfuls?|"
              r"eggs?|bites?|pints?|quarts?")
_AMOUNT_START = re.compile(
    r"\s+(?:(?:approximately|about|around|roughly|maybe|like|some|nearly|almost)\s+)?"
    r"(?=(?:\d+(?:\.\d+)?|a|an|half|quarter|a quarter|a half)\s+(?:of\s+)?(?:"
    + UNIT_WORDS + r")\b)", re.I)
_NUMBER_START = re.compile(r"(?<=[a-z])\s+(?=(?:\d+(?:\.\d+)?|half|quarter)\s+[a-z])", re.I)
_FRACTION = re.compile(r"\b(\d+)\s*/\s*(\d+)(?=\s*(?:of\s+)?(?:" + UNIT_WORDS + r")\b)", re.I)

SYMPTOMS = {
    "headache": ["headache", "head ache", "head hurt", "head hurting", "head started hurting",
                 "head was hurting", "head ached", "head was pounding", "head pounding"],
    "migraine": ["migraine"],
    "nausea": ["nausea", "nauseous", "nauseated", "queasy", "sick to my stomach"],
    "bloating": ["bloating", "bloated"],
    "stomach pain": ["stomach ache", "stomachache", "stomach pain", "stomach hurt",
                     "belly ache", "bellyache", "tummy ache", "abdominal pain"],
    "cramps": ["cramps", "cramping"],
    "heartburn": ["heartburn", "heart burn", "acid reflux", "reflux", "indigestion"],
    "diarrhea": ["diarrhea", "diarrhoea", "loose stool"],
    "constipation": ["constipation", "constipated"],
    "gas": ["gassy", "gas pains", "gas"],
    "vomiting": ["vomited", "vomiting", "threw up", "throwing up"],
    "fatigue": ["fatigue", "fatigued", "exhausted", "worn out", "tired"],
    "dizziness": ["dizzy", "dizziness", "lightheaded", "light headed", "light-headed"],
    "joint pain": ["joint pain", "joints hurt", "joints ached", "achy joints", "joints were sore"],
    "back pain": ["back pain", "backache", "back ache", "back hurt", "back was sore"],
    "muscle aches": ["muscle aches", "muscle ache", "muscles ached", "sore muscles",
                     "muscle pain"],
    "rash": ["rash", "hives"],
    "itching": ["itchy", "itching"],
    "cough": ["coughing", "cough"],
    "sore throat": ["sore throat"],
    "congestion": ["congested", "congestion", "stuffy nose", "runny nose"],
    "fever": ["feverish", "fever"],
    "chills": ["chills"],
    "anxiety": ["anxious", "anxiety"],
    "palpitations": ["palpitations", "heart racing", "racing heart", "heart was racing"],
    "shortness of breath": ["short of breath", "shortness of breath", "winded"],
    "brain fog": ["brain fog", "foggy"],
    "insomnia": ["couldn't sleep", "could not sleep", "insomnia"],
}
_SYM_TERMS = sorted(((t, name) for name, terms in SYMPTOMS.items() for t in terms),
                    key=lambda x: -len(x[0]))
BODY_PAIN = re.compile(r"\bmy (\w+) (?:started |was |is |kept |had been )?(?:hurt|hurts|"
                       r"hurting|ached|aches|aching|sore)\b", re.I)
BODY_PAIN_NAME = {"head": "headache", "back": "back pain", "stomach": "stomach pain",
                  "belly": "stomach pain", "tummy": "stomach pain", "joints": "joint pain",
                  "muscles": "muscle aches", "legs": "leg pain", "knees": "knee pain"}
NEGATION = re.compile(
    r"\b(?:no|not any|never had|didn't have|did not have|didn't get|did not get|"
    r"without|free of|haven't had|have not had)\s+(?:a\s+|any\s+|an\s+)?$", re.I)
SEVERITY = [
    re.compile(r"\b(\d{1,2})\s*(?:/|out of|over)\s*10\b", re.I),
    re.compile(r"\b(?:severity|level|rated(?: it)?|rate(?: it)?|scale)\s*(?:of|at|a|was|is)?"
               r"\s*(?:a\s+)?(\d{1,2})\b", re.I),
    re.compile(r"\b(?:like|about|maybe|probably|around|roughly)\s+an?\s+(\d{1,2})\b", re.I),
    re.compile(r"\bwas\s+an?\s+(\d{1,2})\b", re.I),
]

ACTIVITIES = [  # (stored name, words)
    ("Walking", ["went for a walk", "took a walk", "walked", "walking", "walk"]),
    ("Running", ["went for a run", "jogged", "jogging", "running", "ran", "jog", "run"]),
    ("Cycling", ["spin class", "spinning", "cycled", "cycling", "biked", "biking",
                 "bike ride", "rode my bike", "bike"]),
    ("Swimming", ["swam", "swimming", "swim"]),
    ("Yoga", ["yoga"]),
    ("Pilates", ["pilates"]),
    ("Strength", ["lifted weights", "weight training", "strength training", "weights",
                  "lifting"]),
    ("Hiking", ["hiked", "hiking", "hike"]),
    ("Stretching", ["stretched", "stretching"]),
    ("Physical therapy", ["physical therapy", "pt exercises", "physio"]),
    ("Housework", ["yard work", "gardening", "gardened", "vacuumed", "cleaned the house",
                   "housework", "mowed"]),
    ("Dancing", ["danced", "dancing"]),
    ("Gym", ["worked out", "workout", "exercised", "exercise", "gym"]),
]
NOT_ACTIVITY = re.compile(r"\bran out\b|\bran into\b|\brun out\b|\bwalked? (?:in|into|"
                          r"through) the door\b", re.I)
INTENSITY = {"light": "light", "easy": "light", "gentle": "light", "slow": "light",
             "moderate": "moderate", "hard": "vigorous", "intense": "vigorous",
             "vigorous": "vigorous"}

MED_GENERIC = re.compile(r"\b(pills?|meds|medications?|medicines?|tablets?|vitamins?|"
                         r"supplements?)\b", re.I)
TOOK = re.compile(r"\b(took|take|taken|had|swallowed)\b", re.I)
MISSED = re.compile(r"\b(forgot|skipped|missed|didn't take|did not take|never took)\b", re.I)

EAT_CUE = re.compile(r"\b(had|ate|eat|eaten|eating|having|drank|drink|drinking|snacked|snack|"
                     r"breakfast|lunch|dinner|supper|brunch|grabbed|munched|nibbled)\b", re.I)

NUMBER_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
        "seventy": 70, "eighty": 80, "ninety": 90}
_NUM_RE = re.compile(
    r"\b(" + "|".join(TENS) + r")(?:[\s-](" + "|".join(list(NUMBER_WORDS)[1:10]) + r"))?\b"
    r"|\b(" + "|".join(NUMBER_WORDS) + r")\b", re.I)

FILLER = re.compile(r"\b(?:um+|uh+|uhm|erm|er|hmm+|you know|i mean|kind of|sort of|"
                    r"basically|so yeah|okay so|ok so)\b,?\s*", re.I)
SPEAKER = re.compile(r"\bspeaker\s*\d+\s*:?", re.I)
STAMP = re.compile(r"\b\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?\b|\[\d{1,2}:\d{2}(?::\d{2})?\]")
SPLIT_SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")
_PRONOUN_START = (r"(?=(?:i|i'm|i've|i'd|my|we|it|then|later|after|afterwards|the|that|"
                  r"also|around|at|about|this|for|had|ate|drank|took|went|walked|woke|got|"
                  r"felt|slept|forgot|skipped|weighed)\b)")
SPLIT_CLAUSE = re.compile(
    r",?\s+(?:and then|then|after that|afterwards|later on|later)\s+"
    r"|,?\s+(?:and|but|so|plus)\s+" + _PRONOUN_START
    + r"|,\s+" + _PRONOUN_START, re.I)
HEADER = re.compile(r"^\s*([A-Za-z][A-Za-z &/]{1,30}):\s*(.*)$")
BULLET = re.compile(r"^\s*(?:[-*•–·]|\d+[.)])\s+")


# ---------------------------------------------------------------------------
# results
# ---------------------------------------------------------------------------
@dataclass
class Unread:
    heard: str
    reason: str


@dataclass
class Reading:
    day: date
    entries: list[dict] = field(default_factory=list)
    unread: list[Unread] = field(default_factory=list)
    clauses: int = 0


@dataclass
class _Ctx:
    day: date
    tz: str
    last: tuple[int, int] | None = None              # last clock time heard
    meal_times: dict = field(default_factory=dict)  # slot -> (h, m)
    bed: tuple[date, tuple[int, int], str] | None = None
    seen: dict = field(default_factory=dict)        # id base -> count
    said_at: tuple[int, int] | None = None          # when a phone note was spoken


# ---------------------------------------------------------------------------
# reading files
# ---------------------------------------------------------------------------
def read_file(path) -> str:
    """Text out of a transcript export: .txt, .md, .srt/.vtt subtitles, .docx."""
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix == ".docx":
        with zipfile.ZipFile(p) as z:
            xml = z.read("word/document.xml").decode("utf-8", "replace")
        paras = []
        for para in re.split(r"</w:p>", xml):
            bits = re.findall(r"<w:t(?:\s[^>]*)?>(.*?)</w:t>", para, flags=re.S)
            text = html.unescape("".join(bits)).strip()
            if text:
                paras.append(text)
        return "\n".join(paras)
    if suffix not in TEXT_SUFFIXES:
        raise ValueError(f"{p.name} is not a transcript this app can read. Export the "
                         "transcript as a text (.txt), Word (.docx) or subtitle (.srt) "
                         "file and choose that instead.")
    text = p.read_text(encoding="utf-8-sig", errors="replace")
    if suffix in (".srt", ".vtt"):
        lines = []
        for ln in text.splitlines():
            s = ln.strip()
            if not s or s.isdigit() or "-->" in s or s.upper() == "WEBVTT":
                continue
            lines.append(s)
        text = "\n".join(lines)
    return text


def day_from_name(path) -> date | None:
    """A date in the file name (2026-12-11, 20261211, Dec 11 2026), if any."""
    name = Path(path).stem
    m = re.search(r"(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})", name)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            pass
    m = re.search(r"([A-Za-z]{3,9})[\s_-]*(\d{1,2})(?:st|nd|rd|th)?[\s_,-]*(20\d{2})", name)
    if m:
        for fmt in ("%b %d %Y", "%B %d %Y"):
            try:
                return datetime.strptime(f"{m[1][:3] if fmt == '%b %d %Y' else m[1]} "
                                         f"{m[2]} {m[3]}", fmt).date()
            except ValueError:
                continue
    return None


# ---------------------------------------------------------------------------
# text clean-up and splitting
# ---------------------------------------------------------------------------
def _numbers(text: str) -> str:
    def sub(m):
        if m.group(1):
            return str(TENS[m.group(1).lower()] +
                       (NUMBER_WORDS[m.group(2).lower()] if m.group(2) else 0))
        return str(NUMBER_WORDS[m.group(3).lower()])
    text = _NUM_RE.sub(sub, text)
    # "1/4 cup" is a quarter cup; "6/10" with no unit after it is left alone
    return _FRACTION.sub(lambda m: f"{int(m.group(1)) / int(m.group(2)):g}"
                         if int(m.group(2)) else m.group(0), text)


def _lines(text: str) -> list[str]:
    """Logical lines. Transcripts wrap mid-sentence ("an hour after lunch /
    my head started hurting"), so a line joins the one before it unless that
    one ended a sentence, or this one is a heading, a bullet, or follows a
    speaker label, timestamp or blank line."""
    out: list[str] = []
    joinable = False
    for raw in text.splitlines():
        marker = bool(SPEAKER.search(raw) or STAMP.search(raw))
        line = STAMP.sub(" ", SPEAKER.sub(" ", raw)).strip()
        if not line:
            joinable = False
            continue
        bullet = bool(BULLET.match(line))
        line = BULLET.sub("", line).strip()
        heading = bool(HEADER.match(line)) and not re.search(r"\d", line.split(":")[0])
        if joinable and out and not (bullet or heading or marker):
            out[-1] = f"{out[-1]} {line}"
        else:
            out.append(line)
        joinable = not re.search(r"[.!?:;]\s*$", line) and not heading
    return out


def clauses(text: str) -> list[str]:
    """Split a transcript into short statements, one thing each where possible."""
    out = []
    for line in _lines(text):
        h = HEADER.match(line)
        if h and not re.search(r"\d", h.group(1)):
            head, rest = h.group(1).strip().lower(), h.group(2).strip()
            if head in SLOT_TIMES:
                line = f"for {head} {rest}" if rest else ""
            elif head.rstrip("s") in ("snack",):
                line = f"for snack {rest}" if rest else ""
            else:
                line = rest          # "Symptoms:", "Exercise:" — the header is a label
            if not line:
                continue
        for sentence in SPLIT_SENTENCE.split(line):
            sentence = FILLER.sub("", sentence).strip(" .!?;,")
            if not sentence:
                continue
            for part in SPLIT_CLAUSE.split(sentence):
                part = part.strip(" .!?;,")
                if part:
                    out.append(part)
    return out


# ---------------------------------------------------------------------------
# times and durations
# ---------------------------------------------------------------------------
_MER = r"(a\.?\s?m\.?(?![a-z])|p\.?\s?m\.?(?![a-z])|o'?\s?clock)"
_TIME_PATTERNS = [
    re.compile(r"\b(?:at|around|about|by|near|roughly|approximately|from|until|till|to)\s+"
               r"(\d{1,2})(?:[:.](\d{2}))?\s*" + _MER + r"?(?![\d/])", re.I),
    re.compile(r"\b(\d{1,2}):(\d{2})\s*" + _MER + r"?", re.I),
    re.compile(r"\b(\d{1,2})(?:\.(\d{2}))?\s*" + _MER, re.I),
]


def _times(text: str) -> list[tuple[int, int, str, int]]:
    """Clock times in the order said: (hour, minute, meridiem or '', position)."""
    found: dict[int, tuple] = {}
    for rx in _TIME_PATTERNS:
        for m in rx.finditer(text):
            h, mi = int(m.group(1)), int(m.group(2) or 0)
            mer = (m.group(3) or "").lower().replace(".", "").replace(" ", "")
            if h > 23 or mi > 59:
                continue
            if mer in ("", "oclock", "o'clock") and rx is _TIME_PATTERNS[0]:
                # "at 6" right before "out of 10" or a unit is not a time, and
                # "approximately 2" / "about 1 oz" are amounts
                tail = text[m.end():m.end() + 16].lower()
                if re.match(r"\s*(out of|/|over|minutes|mins|hours|percent|of\b|(?:"
                            + UNIT_WORDS + r")\b)", tail):
                    continue
                prep = m.group(0).split()[0].lower()
                if prep in ("approximately", "roughly", "near") and not mer \
                        and m.group(2) is None:
                    continue
            pos = m.start(1)
            if not any(abs(pos - p) < 4 for p in found):
                found[pos] = (h, mi, mer, pos)
    return [found[k] for k in sorted(found)]


def _clock(h: int, m: int, mer: str, text: str, why: list, role: str = "") -> tuple[int, int]:
    if mer.startswith("p") and h < 12:
        return h + 12, m
    if mer.startswith("a"):
        return (0 if h == 12 else h), m
    if h >= 13 or h == 0:
        return h, m
    if role == "bed":
        if 6 <= h <= 11:
            return h + 12, m
        return (0 if h == 12 else h), m
    if role == "wake":
        return h, m
    if PM_HINT.search(text) and h < 12:
        return h + 12, m
    if AM_HINT.search(text):
        return h, m
    if re.search(r"\blunch\b", text, re.I):
        return (h + 12, m) if 1 <= h <= 6 else (h, m)     # lunch at 1 is 1 pm
    if 1 <= h <= 6:
        why.append(f"“{h}” taken as {h} pm; say am or pm to be sure")
        return h + 12, m
    return h, m


def _duration(text: str) -> int | None:
    t = text.lower()
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:hours?|hrs?)\s*(?:and\s*)?(\d+)\s*(?:minutes?|mins?)", t)
    if m:
        return int(round(float(m[1]) * 60 + int(m[2])))
    if re.search(r"\b(?:an?|1)\s+hour\s+and\s+a\s+half\b", t):
        return 90
    m = re.search(r"(\d+(?:\.\d+)?)\s+and\s+a\s+half\s+hours?", t)
    if m:
        return int(round(float(m[1]) * 60 + 30))
    if re.search(r"\bhalf\s+an?\s+hour\b", t):
        return 30
    if re.search(r"\bquarter\s+of\s+an?\s+hour\b", t):
        return 15
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:hours?|hrs?)\b", t)
    if m:
        return int(round(float(m[1]) * 60))
    if re.search(r"\ban?\s+hour\b", t):
        return 60
    m = re.search(r"(\d+)\s*(?:minutes?|mins?)\b", t)
    if m:
        return int(m[1])
    return None


def _relative(text: str, ctx: _Ctx, why: list) -> tuple[int, int] | None:
    """'an hour after lunch', 'after dinner': a time measured from a meal."""
    m = re.search(r"(?:(\d+(?:\.\d+)?|an?|half an?)\s*(hours?|hrs?|minutes?|mins?)\s+)?"
                  r"after\s+(breakfast|brunch|lunch|dinner|supper|eating)", text, re.I)
    if not m:
        return None
    slot = m.group(3).lower()
    if slot == "eating":
        base = ctx.last
        if base is None:
            return None
    else:
        base = ctx.meal_times.get(slot) or SLOT_TIMES[slot]
        if slot not in ctx.meal_times:
            why.append(f"{slot} time not said — counted from {_hm(base)}")
    if m.group(1):
        n = m.group(1).lower()
        amount = 0.5 if n.startswith("half") else 1.0 if n in ("a", "an") else float(n)
        offset = amount * (60 if m.group(2).lower().startswith("h") else 1)
    else:
        offset = 30
        why.append(f"“after {slot}” taken as 30 minutes after")
    total = base[0] * 60 + base[1] + int(round(offset))
    total = min(total, 23 * 60 + 59)
    return total // 60, total % 60


def _hm(t: tuple[int, int]) -> str:
    return f"{t[0]:02d}:{t[1]:02d}"


def _when(text: str, ctx: _Ctx, why: list, slot: str | None = None) -> tuple[int, int]:
    """The time a clause is about. Said > measured from a meal > part of day >
    meal default > the previous item's time > noon. Every fallback is noted."""
    ts = _times(text)
    if ts:
        h, m, mer, _p = ts[0]
        return _clock(h, m, mer, text, why)
    rel = _relative(text, ctx, why)
    if rel:
        return rel
    for rx, t, words in PART_OF_DAY:
        if re.search(rx, text, re.I):
            why.append(f"time not said — “{words}” taken as {_hm(t)}")
            return t
    if slot:
        if slot in ctx.meal_times:
            return ctx.meal_times[slot]
        d = SLOT_TIMES[slot]
        if ctx.said_at and abs((ctx.said_at[0] * 60 + ctx.said_at[1]) - (d[0] * 60 + d[1])) <= 150:
            why.append(f"time not said — {slot} set to when you said it ({_hm(ctx.said_at)})")
            return ctx.said_at
        why.append(f"time not said — {slot} set to {_hm(d)}")
        return d
    if ctx.last:
        if ctx.said_at and ctx.last == ctx.said_at:
            why.append(f"time not said — set to when you said it ({_hm(ctx.said_at)})")
        else:
            why.append(f"time not said — same as the item before ({_hm(ctx.last)})")
        return ctx.last
    if ctx.said_at:
        why.append(f"time not said — set to when you said it ({_hm(ctx.said_at)})")
        return ctx.said_at
    why.append("time not said — set to 12:00")
    return (12, 0)


# ---------------------------------------------------------------------------
# detectors: each returns (entries, problems); an entry is (type, data, time, why)
# ---------------------------------------------------------------------------
def _severity(text: str) -> int | None:
    for rx in SEVERITY:
        m = rx.search(text)
        if m and 0 <= int(m.group(1)) <= 10:
            return int(m.group(1))
    return None


def _symptoms(text: str, ctx: _Ctx):
    low = text.lower()
    found, taken = [], []
    for term, name in _SYM_TERMS:
        for m in re.finditer(r"\b" + re.escape(term) + r"\b", low):
            if any(a <= m.start() < b for a, b in taken):
                continue
            if term == "gas" and re.search(r"\bgas (?:station|stove|bill|tank)\b", low):
                continue
            if term == "tired" and re.search(r"\b(?:sick and )?tired of\b", low):
                continue
            taken.append((m.start(), m.end()))
            found.append((m.start(), name))
    for m in BODY_PAIN.finditer(text):
        part = m.group(1).lower()
        name = BODY_PAIN_NAME.get(part, f"{part} pain")
        if not any(n == name for _p, n in found) and \
                not any(a <= m.start() < b for a, b in taken):
            found.append((m.start(), name))
    if not found:
        return [], []
    found.sort()
    entries, names = [], set()
    sev = _severity(text)
    for pos, name in found:
        if name in names:
            continue
        names.add(name)
        why = []
        before = low[max(0, pos - 30):pos]
        none = bool(NEGATION.search(before)) or bool(
            re.search(r"\b(?:no more|not)\s+(?:\w+\s+)?$", before))
        if none:
            data = {"name": name, "severity": 0}
            why.append(f"recorded as none (0 out of 10) because you said no {name}")
        else:
            data = {"name": name, "severity": sev}
            if sev is None:
                why.append("no number out of 10 was said, so no severity is recorded")
            elif len(found) > 1:
                why.append(f"one rating ({sev}/10) was said for several symptoms")
        t = _when(text, ctx, why)
        entries.append(("symptom", data, t, why))
    return entries, []


def _activity(text: str, ctx: _Ctx):
    low = text.lower()
    if NOT_ACTIVITY.search(low):
        return [], []
    for name, words in ACTIVITIES:
        for w in words:
            if re.search(r"\b" + re.escape(w) + r"\b", low):
                minutes = _duration(low)
                if not minutes:
                    return [], [f"{name.lower()} heard, but not for how long — say "
                                "“for 30 minutes”"]
                if minutes > 1440:
                    return [], [f"{minutes} minutes is longer than a day"]
                why = []
                intensity = next((v for k, v in INTENSITY.items()
                                  if re.search(r"\b" + k + r"\b", low)), None)
                # a stated time is when it started; duration-only phrases are not times
                t = _when(text, ctx, why)
                data = {"activity": name, "minutes": minutes}
                if intensity:
                    data["intensity"] = intensity
                return [("activity", data, t, why)], []
    return [], []


def _reading(text: str, ctx: _Ctx):
    low = text.lower()
    out, problems = [], []

    def add(kind, value, value2=None, unit=None, lo=0, hi=1e9):
        if not (lo <= value <= hi) or (value2 is not None and not (30 <= value2 <= 160)):
            problems.append(f"{kind} reading {value:g} looks out of range — check it")
            return
        why = []
        d = {"kind": kind, "value": value}
        if value2 is not None:
            d["value2"] = value2
        if unit:
            d["unit"] = unit
        out.append(("reading", d, _when(text, ctx, why), why))

    m = re.search(r"\b(?:blood pressure|bp)\b\D{0,25}?(\d{2,3})\s*(?:/|over)\s*(\d{2,3})", low)
    if m:
        add("bp", float(m[1]), float(m[2]), lo=60, hi=260)
    m = re.search(r"\b(?:weighed|weigh|weight|scale)\b\D{0,35}?(\d{2,3}(?:\.\d)?)\s*"
                  r"(pounds|lbs?|kilos?|kilograms?|kg)?", low)
    if m:
        kg = bool(m[2]) and m[2].startswith("k")
        add("weight", float(m[1]), unit="kg" if kg else "lb",
            lo=20 if kg else 50, hi=320 if kg else 700)
    m = re.search(r"\b(?:pulse|heart rate|resting heart)\b\D{0,15}?(\d{2,3})\b", low)
    if m:
        add("pulse", float(m[1]), lo=25, hi=250)
    m = re.search(r"\b(?:blood sugar|blood glucose|glucose|sugar (?:was|is|reading))\b"
                  r"\D{0,15}?(\d{2,3})\b", low)
    if m:
        add("glucose", float(m[1]), lo=20, hi=700)
    m = re.search(r"\b(?:temperature|temp)\b\D{0,15}?(\d{2,3}(?:\.\d)?)", low)
    if m:
        v = float(m[1])
        add("temperature", v, unit="°C" if v < 45 else "°F",
            lo=32 if v < 45 else 90, hi=43 if v < 45 else 110)
    m = re.search(r"\b(?:oxygen|o2|spo2|sats?|saturation)\b\D{0,15}?(\d{2,3})\b", low)
    if m:
        add("oxygen", float(m[1]), lo=50, hi=100)
    return out, problems


def _sleep(text: str, ctx: _Ctx, day: date):
    low = text.lower()
    m = re.search(r"\bslept\s+(?:from\s+)?(?:about\s+|around\s+)?(\d{1,2})(?:[:.](\d{2}))?\s*"
                  r"(am|pm|a\.m\.|p\.m\.)?\s*(?:to|until|till|-)\s*(\d{1,2})(?:[:.](\d{2}))?\s*"
                  r"(am|pm|a\.m\.|p\.m\.)?", low)
    bed_said = re.search(r"\b(?:went to bed|went to sleep|fell asleep|got to sleep|"
                         r"turned in|bedtime was|in bed by|lights out)\b", low)
    wake_said = re.search(r"\b(?:woke up|woke|got up|wake up|was up|awake)\b", low)
    why: list[str] = []
    if m:
        bed = _clock(int(m[1]), int(m[2] or 0), (m[3] or "").replace(".", ""), "", why, "bed")
        wake = _clock(int(m[4]), int(m[5] or 0), (m[6] or "").replace(".", ""), "", why,
                      "wake")
        return _night(day, bed, wake, text, why)
    if not bed_said and not wake_said:
        if re.search(r"\bslept\b.*\b(\d+(?:\.\d+)?|an?)\s*(hours?|hrs?)\b", low):
            return [], ["sleep length heard, but not when you went to bed and woke up — "
                        "say “went to bed at 11, woke up at 6:30”"], None
        return [], [], None
    ts = _times(text)
    if bed_said and wake_said and len(ts) >= 2:
        first_is_bed = bed_said.start() < wake_said.start()
        tb, tw = (ts[0], ts[1]) if first_is_bed else (ts[1], ts[0])
        bed = _clock(tb[0], tb[1], tb[2], "", why, "bed")
        wake = _clock(tw[0], tw[1], tw[2], "", why, "wake")
        return _night(day, bed, wake, text, why)
    if bed_said and ts:
        bed = _clock(ts[0][0], ts[0][1], ts[0][2], "", why, "bed")
        return [], [], (bed, text, why)                    # wait for the wake time
    if wake_said and ts:
        wake = _clock(ts[0][0], ts[0][1], ts[0][2], "", why, "wake")
        if ctx.bed:
            _d, bed, bed_text = ctx.bed
            ctx.bed = None
            why.append(f"bedtime from “{bed_text}”")
            return _night(day, bed, wake, f"{bed_text}; {text}", why)
        ctx.last = wake
        return [], ["wake-up time heard, but not when you went to bed, so no night is "
                    "recorded"], None
    return [], [], None


def _night(day: date, bed, wake, text, why):
    wake_dt = datetime.combine(day, datetime.min.time()).replace(hour=wake[0], minute=wake[1])
    bed_dt = wake_dt.replace(hour=bed[0], minute=bed[1])
    if bed_dt >= wake_dt:
        bed_dt -= timedelta(days=1)
    if (wake_dt - bed_dt) > timedelta(hours=18):
        return [], [f"bedtime {_hm(bed)} and wake time {_hm(wake)} make a night longer "
                    "than 18 hours — check the times"], None
    data = {"bed_date": bed_dt.date().isoformat(), "bed_time": _hm(bed)}
    return [("sleep", data, wake, why)], [], None


def _doses(text: str, ctx: _Ctx, regimens):
    low = text.lower()
    missed = bool(MISSED.search(low))
    if not (TOOK.search(low) or missed):
        return [], [], False
    hits, names_taken = [], set()
    for r in regimens:
        name = r["substance_name"].lower()
        if re.search(r"\b" + re.escape(name) + r"\b", low):
            hits.append((r, None))
            names_taken.add(r["regimen_id"])
    if not hits:
        # a misheard name: "metropolol" for Metoprolol
        words = re.findall(r"[a-z][a-z-]{4,}", low)
        for r in regimens:
            first = r["substance_name"].lower().split()[0]
            for w in words:
                if len(first) >= 5 and SequenceMatcher(None, w, first).ratio() >= 0.8:
                    hits.append((r, w))
                    break
    if not hits:
        name = _unknown_med_name(low)
        if name is None:
            if MED_GENERIC.search(low):
                return [], ["a medication was mentioned but not which one — say its "
                            "name, for example “took my metoprolol”"], True
            return [], [], False
        # a medication the PC does not know yet: kept as a dose, so the import
        # can offer to put it on file in one click instead of dropping it
        amount, unit = _med_amount(low)
        why = []
        if _times(text) or _relative(text, ctx, []) or any(
                re.search(rx, text, re.I) for rx, _t, _w in PART_OF_DAY):
            t = _when(text, ctx, why)
        elif ctx.said_at:
            t = ctx.said_at
            why.append(f"time not said — set to when you said it ({_hm(t)})")
        else:
            t = _when(text, ctx, why)
        data = {"name": name, "regimen_id": None,
                "status": "skipped" if missed else "taken"}
        if amount:
            data.update(amount=amount, unit=unit)
        return [("dose", data, t, why)], [], True
    out = []
    for r, heard in hits:
        why = []
        if heard:
            why.append(f"heard “{heard}”, matched to {r['substance_name']}")
        data = {"name": r["substance_name"], "regimen_id": r["regimen_id"],
                "status": "skipped" if missed else "taken"}
        if _times(text) or _relative(text, ctx, []) or any(
                re.search(rx, text, re.I) for rx, _t, _w in PART_OF_DAY):
            t = _when(text, ctx, why)
        elif ctx.said_at:
            t = ctx.said_at
            why.append(f"time not said — set to when you said it ({_hm(t)})")
        elif r["schedule_kind"] == "fixed_times" and r["times_local_json"]:
            slots = json.loads(r["times_local_json"])
            t = (int(slots[0][:2]), int(slots[0][3:5]))
            why.append(f"time not said — put on the {slots[0][:5]} dose")
        else:
            t = _when(text, ctx, why)
        out.append(("dose", data, t, why))
    return out, [], True


_NOT_A_MED = {"walk", "nap", "shower", "bath", "break", "rest", "look", "drive", "while",
              "long", "call", "hike", "photo", "picture", "class", "minute", "moment",
              "bite", "sip", "breath", "seat", "turn", "trip", "ride", "test", "time",
              "care", "note", "notes", "dog", "kids", "car", "bus", "train", "off",
              "out", "over", "part", "place", "chance", "stroll", "swim", "run",
              "jog", "lunch", "dinner", "breakfast", "snack", "it", "them", "that",
              "this", "some", "one", "two", "advantage", "pictures", "photos",
              "selfie", "survey", "quiz", "exam", "nothing", "anything", "something",
              "blood", "pressure", "temperature", "temp", "weight", "pulse", "sugar",
              "glucose", "reading", "readings", "measurement", "measurements", "oxygen",
              "heart", "bp", "nap", "naps", "seconds", "minutes", "hours", "steps",
              "stairs", "elevator", "medicine", "deep", "pain", "notice", "place"}
_GENERIC_MED = {"pill", "pills", "meds", "med", "medication", "medications", "medicine",
                "medicines", "tablet", "tablets", "capsule", "capsules", "vitamins",
                "supplements", "supplement", "dose", "doses", "shot", "shots"}
_MED_STOP = {"at", "this", "with", "and", "for", "in", "on", "before", "after", "around",
             "about", "today", "tonight", "morning", "evening", "afternoon", "night",
             "pill", "pills", "tablet", "tablets", "capsule", "capsules", "dose", "as",
             "when", "because", "but", "then", "again", "too", "also", "like", "usual",
             "mg", "mcg", "milligrams", "micrograms", "ml", "iu", "units", "unit", "so",
             "once", "twice", "yesterday", "now", "just", "earlier", "later", "by", "to",
             "with", "of", "from", "until", "pm", "am", "a.m.", "p.m."}


def _unknown_med_name(low: str) -> str | None:
    """'took my vitamin d at 8' -> 'Vitamin D'. None when nothing that looks
    like a medication name follows the verb."""
    m = re.search(r"\b(?:took|take|taken|swallowed|forgot|skipped|missed|"
                  r"didn't take|did not take|never took)\s+(.*)", low)
    if not m:
        return None
    words = re.findall(r"[a-z0-9][a-z0-9'-]*", re.split(r"[,.;!?:]", m.group(1))[0])
    while words and (words[0] in ("my", "the", "a", "an", "some", "half", "of", "both",
                                  "all", "another", "one", "two", "three", "four",
                                  "mg", "mcg", "milligrams", "micrograms", "ml", "iu",
                                  "units", "unit", "g")
                     or re.fullmatch(r"\d+(?:\.\d+)?", words[0])):
        words.pop(0)
    if not words or not re.fullmatch(r"[a-z][a-z-]{2,}", words[0]) \
            or words[0] in _NOT_A_MED:
        return None
    if words[0] in _GENERIC_MED or (words[0] == "vitamins"):
        return None
    name = []
    for w in words[:3]:
        if w in _MED_STOP or w in _GENERIC_MED or re.fullmatch(r"\d+(?:\.\d+)?", w):
            break
        name.append(w)
    if not name:
        return None
    # "vitamin" alone means vitamins in general unless a letter or number follows
    if name == ["vitamin"]:
        return None
    return " ".join(w.upper() if len(w) <= 2 else w.capitalize() for w in name)


def _med_amount(low: str):
    m = re.search(r"(\d+(?:\.\d+)?)\s*(mg|mcg|milligrams?|micrograms?|ml|iu|units?|g)\b",
                  low)
    if m:
        unit = {"milligram": "mg", "milligrams": "mg", "microgram": "mcg",
                "micrograms": "mcg", "units": "unit"}.get(m[2], m[2])
        return float(m[1]), ("IU" if unit == "iu" else unit)
    m = re.search(r"\b(\d+|one|two|three|four|half a)\s+(pills?|tablets?|capsules?)\b",
                  low)
    if m:
        n = {"one": 1, "two": 2, "three": 3, "four": 4, "half a": 0.5}.get(m[1])
        n = float(m[1]) if n is None else float(n)
        return n, ("capsule" if m[2].startswith("capsule") else "tablet")
    return None, None


# ---------------------------------------------------------------------------
# a spoken medication list: "my medications: lisinopril 10 mg, sumatriptan as
# needed, multivitamin". Not doses taken: medications to put on file.
# ---------------------------------------------------------------------------
MED_LIST_LEAD = re.compile(
    r"^\s*(?:my\s+(?:current\s+|daily\s+|regular\s+)?(?:medications?|meds|medicines?|"
    r"prescriptions?|pills)(?:\s+list)?(?:\s+(?:are|is|include))?|"
    r"(?:current\s+)?medications?(?:\s+list)?(?:\s+(?:are|is|include))?|"
    r"(?:the\s+)?meds\s+i\s+(?:take|am\s+on|'m\s+on)(?:\s+are)?|"
    r"i\s+(?:take|am\s+taking|'m\s+taking|am\s+on|'m\s+on)\s+(?:these\s+)?"
    r"(?:medications?|meds|medicines?)(?:\s+(?:daily|every\s+day))?)\s*[:,-]?\s*",
    re.I)
_DOSE_UNIT = {"mg": "mg", "milligram": "mg", "milligrams": "mg", "mcg": "mcg",
              "microgram": "mcg", "micrograms": "mcg", "ug": "mcg", "g": "g", "gram": "g",
              "grams": "g", "ml": "mL", "milliliter": "mL", "milliliters": "mL",
              "iu": "IU", "units": "unit", "unit": "unit", "percent": "%", "%": "%"}
_TWO_WORD = {("vitamin",), ("fish", "oil"), ("folic", "acid"), ("omega", "3"),
             ("co", "q10"), ("coq", "10"), ("vitamin", "b"), ("b", "12"), ("st", "john's")}
_LIST_SKIP = {"and", "also", "plus", "then", "my", "the", "of", "daily", "day", "once",
              "twice", "every", "each", "at", "night", "bedtime", "morning", "evening",
              "in", "with", "food", "meals", "tablet", "tablets", "pill", "pills",
              "capsule", "capsules", "by", "mouth", "per", "i", "take", "taking",
              "times", "time", "weekly", "week", "a", "an", "one", "um", "uh",
              "medications", "medication", "meds"}


def _split_names(words: list[str]) -> list[str]:
    """Several names said in a row with no strength between them: most drug
    names are one word, a few well-known ones are two ("vitamin d", "fish oil").
    A lone letter belongs to the word before it ("zorbo a")."""
    out: list[list[str]] = []
    i = 0
    while i < len(words):
        w = words[i]
        if len(w) <= 2 and not w.isdigit() and out and w not in ("a", "an") or \
                (w in ("a",) and out and i + 1 < len(words) and words[i + 1].isdigit()):
            out[-1].append(w)
        elif w == "vitamin" and i + 1 < len(words) and len(words[i + 1]) <= 3:
            out.append([w, words[i + 1]])
            i += 1
        elif i + 1 < len(words) and (w, words[i + 1]) in _TWO_WORD:
            out.append([w, words[i + 1]])
            i += 1
        elif w in _LIST_SKIP:
            pass
        else:
            out.append([w])
        i += 1
    return [" ".join(x) for x in out]


def _med_name(words: str) -> str:
    return " ".join(w.upper() if len(w) <= 2 or re.fullmatch(r"[a-z]?\d+", w)
                    else w.capitalize() for w in words.split())


def med_list_items(text: str) -> list[dict]:
    """'lipitoor 10 mg synthroyd 4 mg ibuprofen as needed multivitamin' ->
    [{name, amount, unit, count, as_needed}, ...]. Names are as heard; the
    import lets each be corrected before it is put on file."""
    low = text.lower().replace(",", " , ").replace("×", " x ")
    toks = re.findall(r"\d+(?:\.\d+)?|[a-z][a-z0-9'-]*|[,*%]", low)
    items: list[dict] = []
    names: list[str] = []

    def close(amount=None, unit=None):
        found = _split_names(names)
        names.clear()
        if not found:
            return None
        for n in found[:-1]:
            items.append({"name": _med_name(n), "amount": None, "unit": None,
                          "count": None, "as_needed": False})
        items.append({"name": _med_name(found[-1]), "amount": amount, "unit": unit,
                      "count": None, "as_needed": False})
        return items[-1]

    i = 0
    while i < len(toks):
        tok = toks[i]
        if re.fullmatch(r"\d+(?:\.\d+)?", tok) and names:
            amount, unit = float(tok), None
            nxt = toks[i + 1] if i + 1 < len(toks) else ""
            if nxt in _DOSE_UNIT:
                unit = _DOSE_UNIT[nxt]
                i += 1
            else:
                # a unit run into the next word: "10 mgelmo" is "10 mg, elmo"
                m = re.fullmatch(r"(mg|mcg)([a-z]{3,})", nxt)
                if m:
                    unit = m.group(1)
                    toks[i + 1] = m.group(2)
            item = close(amount, unit)
            # "0.375 g * 3", "x 2": how many at a time
            j = i + 1
            if item and j + 1 < len(toks) and toks[j] in ("*", "x", "times") and \
                    re.fullmatch(r"\d+", toks[j + 1]):
                item["count"] = int(toks[j + 1])
                i = j + 1
        elif tok == "as" and i + 1 < len(toks) and toks[i + 1] == "needed" or tok == "prn":
            item = close() if names else (items[-1] if items else None)
            if item:
                item["as_needed"] = True
            i += 1 if tok == "as" else 0
        elif tok == ",":
            close()
        elif re.fullmatch(r"\d+(?:\.\d+)?", tok):
            pass                         # a number with nothing named before it
        elif tok in _DOSE_UNIT and not names:
            pass
        else:
            names.append(tok)
        i += 1
    close()
    # nothing that is a whole word of the lead ("medications") or filler
    return [it for it in items if re.search(r"[a-z]{3,}", it["name"].lower())]


def _med_lists(text: str) -> tuple[list[tuple[str, list[dict]]], str]:
    """Take out every sentence that is a medication list; return them with
    their items, and the rest of the text for the ordinary reader."""
    found, keep = [], []
    in_list = False
    for line in _lines(text):
        h = HEADER.match(line)
        if h and h.group(1).strip().lower() in ("medications", "medication", "meds",
                                                "medicines", "my medications",
                                                "current medications", "my meds"):
            in_list = True
            if h.group(2).strip():
                found.append((h.group(2).strip(), med_list_items(h.group(2))))
            continue
        if in_list and (BULLET.match(line) or not re.search(
                r"\b(?:had|ate|drank|took|felt|walked|slept|woke)\b", line, re.I)):
            item = BULLET.sub("", line).strip()
            if item and not HEADER.match(line):
                found.append((item, med_list_items(item)))
                continue
        in_list = False
        rest = []
        for sentence in SPLIT_SENTENCE.split(line):
            m = MED_LIST_LEAD.match(FILLER.sub("", sentence))
            if m and len(sentence) > m.end() + 2:
                body = FILLER.sub("", sentence)[m.end():]
                found.append((sentence.strip(), med_list_items(body)))
            else:
                rest.append(sentence)
        if rest:
            keep.append(" ".join(rest))
    return [(s, items) for s, items in found if items], "\n".join(keep)


def _water(text: str, ctx: _Ctx):
    low = text.lower()
    if "water" not in low or re.search(r"\bwater(?:melon|cress)\b", low):
        return [], []
    others = re.sub(r"\b(?:i|had|drank|drink|a|an|of|water|glass(?:es)?|bottles?|cups?|"
                    r"mugs?|ml|milliliters?|millilitres?|oz|ounces?|liters?|litres?|"
                    r"\d+(?:\.\d+)?|and|some|more|plain|tap|sparkling|today|this|morning|"
                    r"afternoon|evening|at|around|about|with|lunch|dinner|breakfast|"
                    r"am|pm|o'?clock|then|also|later|just|another|full|big|small|large|"
                    r"cold|warm|hot|ice|iced|glassful|myself|bottled|filtered|room|"
                    r"temperature|:)\b", " ", low)
    if re.search(r"[a-z]{3,}", others):
        return [], []                    # water among other foods: the meal reader has it
    m = re.search(r"(\d+(?:\.\d+)?|an?)\s*(glass(?:es)?|bottles?|cups?|mugs?|ml|milliliters?|"
                  r"millilitres?|oz|ounces?|liters?|litres?|l)\b", low)
    if not m:
        return [], ["water heard, but not how much — say “a glass” or “500 ml”"]
    n = 1.0 if m[1] in ("a", "an") else float(m[1])
    unit = m[2]
    why = []
    if unit.startswith("glass"):
        ml = n * 250
        why.append("a glass taken as 250 mL")
    elif unit.startswith("bottle"):
        ml = n * 500
        why.append("a bottle taken as 500 mL")
    elif unit.startswith(("cup", "mug")):
        ml = n * 240
    elif unit in ("oz", "ounce", "ounces"):
        ml = round(n * 29.57)
    elif unit.startswith(("liter", "litre")) or unit == "l":
        ml = n * 1000
    else:
        ml = n
    if not 1 <= ml <= 10000:
        return [], [f"{ml:g} mL of water looks wrong — check it"]
    return [("water", {"ml": round(ml)}, _when(text, ctx, why), why)], []


_DESCRIBING = {"a", "an", "the", "of", "some", "fresh", "plain", "small", "large", "big",
               "medium", "little", "hot", "cold", "warm", "cooked", "raw", "homemade",
               "shredded", "sliced", "chopped", "diced", "grated", "sharp", "mild",
               "boiled", "hard", "soft", "fried", "baked", "grilled", "roasted", "toasted",
               "steamed", "scrambled", "whole", "low", "fat", "free", "light", "my",
               "with", "and", "on", "in", "for", "or", "bit", "piece", "pieces"}


def _unrecognised(said: str, food_name: str) -> str:
    """Words of a spoken food that the matched food's name does not contain,
    skipping describing words ("shredded", "hard boiled")."""
    name = set(re.findall(r"[a-z]+", (food_name or "").lower()))
    stems = {w.rstrip("s") for w in name}
    unit = re.compile(r"^(?:" + UNIT_WORDS + r")$")
    missing = [w for w in re.findall(r"[a-z]+", said.lower())
               if len(w) > 2 and w not in _DESCRIBING and w not in name
               and w.rstrip("s") not in stems and not unit.match(w)]
    return " ".join(missing)


def _shorter_match(item, index):
    """Spoken descriptions carry words the food list does not: "shredded sharp
    cheddar cheese". Drop leading words one at a time until a food matches,
    and say what was matched."""
    words = item.text.split()
    qty = f"{item.quantity:g} {item.unit} " if item.quantity and item.unit else (
        f"{item.quantity:g} " if item.quantity else "")
    for start in range(1, len(words)):
        tail = " ".join(words[start:])
        trial = P.parse(qty + tail, index).items
        if len(trial) == 1 and trial[0].resolved and not trial[0].blocking:
            trial[0].assumptions.insert(
                0, f"“{item.text}” matched as {trial[0].food_name} (from “{tail}”)")
            return trial[0]
    return None


def _meal(text: str, ctx: _Ctx, index: P.FoodIndex):
    low = text.lower()
    # "coffee and a banana" with no "had"/"ate" is still a meal when it is
    # short and every part is a known food; otherwise it stays unread
    bare = not EAT_CUE.search(low)
    if bare and len(low.split()) > 8:
        return [], [], False
    slot = None
    m = re.search(r"\b(breakfast|brunch|lunch|dinner|supper|snack)\b", low)
    if m:
        slot = m.group(1)
    work = text
    work = re.sub(r"(?i)^(?:and\s+|then\s+|also\s+)*(?:for\s+)?(?:my\s+|a\s+)?"
                  r"(breakfast|brunch|lunch|dinner|supper|snack)\s*(?:was|were|i had|i ate|"
                  r"had|ate|:)?\s*", "", work)
    work = re.sub(r"(?i)\b(?:for|as)\s+(?:my\s+|a\s+)?(breakfast|brunch|lunch|dinner|supper|"
                  r"snack)\b", " ", work)
    work = re.sub(r"(?i)\b(?:i|we)\s+(?:also\s+|just\s+)?(?:had|ate|drank|grabbed|"
                  r"snacked on|munched on|nibbled on|had some)\b", " ", work)
    work = re.sub(r"(?i)\b(?:i am|i'm|we are|we're|am|was|were)?\s*(?:having|eating|"
                  r"drinking)\b", " ", work)
    # spoken lists come without commas ("egg approximately 2 oz of lettuce about
    # 1 oz of cheddar"): a new amount starts a new food
    work = _AMOUNT_START.sub(", ", work)
    work = _NUMBER_START.sub(", ", work)
    work = re.sub(r"(?i)\b(?:this morning|this afternoon|this evening|tonight|today|"
                  r"for a snack)\b", " ", work)
    for rx in _TIME_PATTERNS:
        work = rx.sub(" ", work)
    work = re.sub(r"\s+", " ", work).strip(" ,.")
    if not work:
        return [], [], False
    why: list[str] = []
    t = _when(text, ctx, why, slot=slot)
    if slot is None:
        mins = t[0] * 60 + t[1]
        slot = ("breakfast" if mins < 630 else "lunch" if mins < 900
                else "dinner" if 1020 <= mins <= 1290 else "snack")
        why.append(f"meal not named — called it {slot} from the time")
    proposal = P.parse(work, index)
    if bare and (not proposal.items or any(not it.resolved or it.blocking
                                           for it in proposal.items)):
        return [], [], False
    items, problems = [], []
    for k, it in enumerate(proposal.items):
        if it.needs_food:
            retry = _shorter_match(it, index)
            if retry is not None:
                proposal.items[k] = it = retry
        if it.resolved and not it.blocking:
            items.append({"code": f"food:{it.food_id}", "name": it.food_name,
                          "quantity": it.quantity, "unit": it.unit})
            why.extend(it.assumptions)
            left_out = _unrecognised(it.text, it.food_name)
            if left_out:
                why.append(f"in “{it.text}”, “{left_out}” was not recognised and is "
                           f"not in this entry")
        elif it.needs_food:
            problems.append(f"no food called “{it.text}” in the food list — add it as "
                            "your own food, or log it by hand")
        else:
            problems.append("; ".join(it.assumptions) or f"“{it.text}” needs an amount")
    if not items:
        if problems and len(problems) == len(proposal.items) and len(proposal.items) == 1:
            return [], problems, True
        return [], problems, bool(problems)
    return [("meal", {"meal": slot, "items": items}, t, why)], problems, True


# ---------------------------------------------------------------------------
# the reader
# ---------------------------------------------------------------------------
def _id(day: date, kind: str, heard: str, ctx: _Ctx) -> str:
    base = f"{day.isoformat()}|{kind}|{re.sub(r'[^a-z0-9]+', ' ', heard.lower()).strip()}"
    n = ctx.seen.get(base, 0)
    ctx.seen[base] = n + 1
    return hashlib.sha1(f"{base}|{n}".encode("utf-8")).hexdigest()[:20]


def read(con, text: str, day: date, tz: str, index: P.FoodIndex | None = None,
         said_at: str | None = None) -> Reading:
    """Turn a transcript into proposed entries and a list of sentences not read.

    `said_at` ("HH:MM") is when a short phone note was spoken: a time not said
    in the note then means "now", not noon."""
    if index is None:
        from . import foodpack as FP
        index = FP.FastFoodIndex.load(con)
    regimens = meds.current_regimens(con)
    ctx = _Ctx(day=day, tz=tz)
    if said_at:
        ctx.said_at = (int(said_at[:2]), int(said_at[3:5]))
    reading = Reading(day=day)
    lists, text = _med_lists(text)
    for heard, items in lists:
        t = ctx.said_at or (12, 0)
        for n, it in enumerate(items):
            data = {"name": it["name"], "amount": it["amount"], "unit": it["unit"],
                    "count": it["count"], "as_needed": it["as_needed"],
                    "note": f"dictated: {heard}"}
            why = [] if it["amount"] else ["no strength said"]
            reading.entries.append({
                "id": _id(day, "medication", f"{heard}#{n}", ctx), "rev": 1,
                "type": "medication", "date": day.isoformat(), "time": _hm(t), "tz": tz,
                "data": data, "heard": heard, "assumptions": why,
                "origin_note": ORIGIN_NOTE})
    parts = clauses(text)
    reading.clauses = len(parts)
    for heard in parts:
        work = _numbers(heard)
        sleepy = re.search(r"\b(?:bed|slept|sleep|asleep|woke|wake|got up)\b", work, re.I)
        back = re.search(r"\byesterday\b", work, re.I) or (
            re.search(r"\blast night\b", work, re.I) and not sleepy)
        clause_day = day - timedelta(days=1) if back else day
        found: list[tuple] = []
        problems: list[str] = []

        sl, sp, pending = _sleep(work, ctx, clause_day)
        found += sl
        problems += sp
        if pending:
            ctx.bed = (clause_day, pending[0], heard)
        for detect in (_reading, _activity, _water):
            e, p = detect(work, ctx)
            found += e
            problems += p
        e, p, _claimed = _doses(work, ctx, regimens)
        found += e
        dose_problems = p
        e, p = _symptoms(work, ctx)
        found += e
        problems += p
        if not found:
            problems += dose_problems
        water_claimed = any(x.startswith("water heard") for x in problems)
        if not found and not pending and not water_claimed:
            e, p, _claimed = _meal(work, ctx, index)
            found += e
            problems += p

        for kind, data, t, why in found:
            data = dict(data)
            data["note"] = f"dictated: {heard}"
            entry_day = clause_day
            entry = {"id": _id(entry_day, kind, heard, ctx), "rev": 1, "type": kind,
                     "date": entry_day.isoformat(), "time": _hm(t), "tz": tz,
                     "data": data, "heard": heard, "assumptions": list(why),
                     "origin_note": ORIGIN_NOTE}
            reading.entries.append(entry)
            if kind != "sleep":
                ctx.last = t
            if kind == "meal":
                ctx.meal_times[data["meal"]] = t
        for p in problems:
            reading.unread.append(Unread(heard, p))
        if not found and not problems and pending is None:
            reading.unread.append(Unread(heard, "nothing to record was found in this "
                                                "sentence"))
    if ctx.bed:
        _d, _t, bed_text = ctx.bed
        reading.unread.append(Unread(bed_text, "bedtime heard, but not when you woke up, "
                                               "so no night is recorded"))
    return reading


def plan(con, reading: Reading) -> list[PS.Change]:
    """Preview rows, using the phone import's checks and duplicate detection."""
    changes = PS.plan(con, {"entries": reading.entries}, source=SOURCE)
    order = {e["id"]: i for i, e in enumerate(reading.entries)}
    changes.sort(key=lambda c: order.get(str(c.entry.get("id")), 0))
    return changes


def apply(con, changes: list[PS.Change]) -> dict:
    return PS.apply(con, changes, device="dictation", source=SOURCE,
                    origin_note=ORIGIN_NOTE)
