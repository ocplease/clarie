"""Turn a deadline as it was said in a meeting ("tomorrow", "今週か来週", "middle of December", "下周四") into a date.

Relative words are counted from the meeting's own date, not from today, so "today 2 p.m." said on 11/16 means 11/16.
When a phrase names several dates ("today or early tomorrow", "本周/下周") the latest one is the deadline.
"This week" / "next week" mean that week's Friday (a working week). Nothing here calls a model: it is cheap enough
to run on every read, so meetings processed before due dates were stored get them too."""
import re, datetime, calendar

D = datetime.date

MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m} | {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
MONTHS["sept"] = 9
MON_RE = "|".join(sorted(MONTHS, key=len, reverse=True))
MON_BARE_RE = "|".join(m.lower() for m in calendar.month_name if m and m != "May")   # a month alone: full names ("may" is a word)
WD_EN = {"monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
         "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6}
WD_EN_RE = "|".join(sorted(WD_EN, key=len, reverse=True))
WD_FULL_RE = "|".join(calendar.day_name).lower()                                       # a weekday alone: full names only
WD_ZH = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6, "末": 5}
WD_JA = {"月": 0, "火": 1, "水": 2, "木": 3, "金": 4, "土": 5, "日": 6}
NONE_WORDS = ("未指定", "未定", "未明确", "unassigned", "tbd", "n/a")


def _iso(d): return d.isoformat() if d else None


def end_of_month(y, m): return D(y, m, calendar.monthrange(y, m)[1])


def _week_day(base, wd, weeks=0):
    """The given weekday in base's week (Monday first), `weeks` weeks later."""
    return base - datetime.timedelta(days=base.weekday()) + datetime.timedelta(days=wd + 7 * weeks)


def _upcoming(base, wd):
    """'Friday' / '周五' with no 'next': the next one on or after the meeting day."""
    d = _week_day(base, wd)
    return d if d >= base else d + datetime.timedelta(days=7)


def _month_day(base, m, day=None, part=None):
    """A month (and day) without a year: the next one from the meeting date (a month long past means next year)."""
    y = base.year + (1 if m < base.month - 1 else 0)
    last = calendar.monthrange(y, m)[1]
    if day: return D(y, m, min(day, last))
    return D(y, m, {"early": 10, "mid": 15}.get(part, last))


def _day_only(base, day):
    """'the 25th' / '12日': this month if still ahead (or the meeting day), otherwise next month."""
    y, m = base.year, base.month
    if day < base.day: m += 1
    if m > 12: y, m = y + 1, 1
    return D(y, m, min(day, calendar.monthrange(y, m)[1]))


def resolve(text, base):
    """The deadline in `text` as a date, counted from `base` (the meeting day), or None when it names no date."""
    if not text or not base: return None
    if isinstance(base, str):
        try: base = D.fromisoformat(base[:10])
        except ValueError: return None
    s = str(text).strip()
    if not s or s.lower() in NONE_WORDS or s.startswith("未指定"): return None
    s = s.replace("　", " ")
    low = s.lower()
    found = []

    def take(rx, fn, flags=re.I):
        nonlocal low
        def rep(mt):
            try:
                d = fn(mt)
                if d: found.append(d)
            except (ValueError, KeyError):
                pass
            return " "
        low = re.sub(rx, rep, low, flags=flags)

    one = datetime.timedelta(days=1)
    # explicit dates first, so their parts aren't read again as "a month" or "a day"
    take(r"(20\d\d)[-/.年](\d{1,2})[-/.月](\d{1,2})日?", lambda m: D(int(m[1]), int(m[2]), int(m[3])))
    take(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?![\d/])", lambda m: _month_day(base, int(m[1]), int(m[2])))
    take(r"(\d{1,2})月(\d{1,2})[日号號]", lambda m: _month_day(base, int(m[1]), int(m[2])))
    take(rf"\b({MON_RE})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", lambda m: _month_day(base, MONTHS[m[1]], int(m[2])))
    take(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({MON_RE})\b", lambda m: _month_day(base, MONTHS[m[2]], int(m[1])))
    # parts of a month: early / mid / end of December, 12月中旬, 12月末
    take(rf"\b(early|beginning of|start of|mid|middle of(?: the)?|late|end of(?: the)?)[\s-]+({MON_RE})\b",
         lambda m: _month_day(base, MONTHS[m[2]], part="early" if m[1].startswith(("early", "beg", "start")) else "mid" if m[1].startswith("mid") else None))
    take(r"(\d{1,2})月(上旬|初|頭|中旬|中|下旬|末|底)",
         lambda m: _month_day(base, int(m[1]), part="early" if m[2] in ("上旬", "初", "頭") else "mid" if m[2] == "中旬" else None))
    # next year
    take(rf"\b({MON_RE})\s+next\s+year\b", lambda m: end_of_month(base.year + 1, MONTHS[m[1]]))
    take(r"(来年|明年)(\d{1,2})月", lambda m: end_of_month(base.year + 1, int(m[2])))
    # weekdays: "next Friday", "下周四" / "下周周四", "来週の月曜日", plain "Friday" / "周五" / "金曜"
    take(rf"\bnext\s+({WD_EN_RE})\b", lambda m: _week_day(base, WD_EN[m[1]], 1))
    take(rf"\bthis\s+({WD_EN_RE})\b|\b({WD_FULL_RE})\b", lambda m: _upcoming(base, WD_EN[m[1] or m[2]]))
    take(r"下(?:个)?(?:周|星期|礼拜)(?:周|星期)?([一二三四五六日天])", lambda m: _week_day(base, WD_ZH[m[1]], 1))
    take(r"(?:本|这|這)?(?:周|星期|礼拜)([一二三四五六日天])", lambda m: _upcoming(base, WD_ZH[m[1]]))
    take(r"来週の?([月火水木金土日])曜", lambda m: _week_day(base, WD_JA[m[1]], 1))
    take(r"(?:今週の?)?([月火水木金土日])曜", lambda m: _upcoming(base, WD_JA[m[1]]))
    # weeks
    take(r"\b(?:early|beginning of|start of)\s+next\s+week\b|下周初|下周一开始|来週(?:頭|初め|はじめ)", lambda m: _week_day(base, 0, 1))
    take(r"\b(?:end of\s+)?next\s+week\b|下(?:个)?(?:周|星期|礼拜)|来週|来周", lambda m: _week_day(base, 4, 1))
    take(r"\b(?:within\s+|by\s+(?:the\s+)?end\s+of\s+|end\s+of\s+)?this\s+week\b|本周|这周|這週|今週|週内|周内", lambda m: max(base, _week_day(base, 4)))
    # months
    take(r"\b(?:end of\s+|within\s+)?next\s+month\b|下(?:个)?月|来月", lambda m: end_of_month(*(base.year + (base.month == 12), base.month % 12 + 1)))
    take(r"\b(?:by\s+(?:the\s+)?)?(?:end of\s+|within\s+)?this\s+month\b|本月|这个月|今月|月末|月底", lambda m: end_of_month(base.year, base.month))
    take(rf"\b({MON_BARE_RE})\b", lambda m: _month_day(base, MONTHS[m[1]]))
    take(r"(?<!\d)(\d{1,2})月(?:中|内|以内)?", lambda m: _month_day(base, int(m[1])))
    # days
    take(r"\bday after tomorrow\b|后天|後天|明後日|あさって", lambda m: base + 2 * one)
    take(r"\btomorrow(?:'s)?\b|明天|明日|あした|あす", lambda m: base + one)
    take(r"\b(?:today|tonight|this (?:morning|afternoon|evening)|later today|end of (?:the )?day|eod|after (?:the|this) (?:meeting|call))\b"
         r"|今天|今日|当天|当日|本日|今晚|会后|会議後|通话后|通話後|今夜", lambda m: base)
    # "the 25th", "12日"
    take(r"\b(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)\b", lambda m: _day_only(base, int(m[1])))
    take(r"(?<![\d月])(\d{1,2})[日号號]", lambda m: _day_only(base, int(m[1])))
    return max(found) if found else None


def resolve_iso(text, base): return _iso(resolve(text, base))
