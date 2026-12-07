"""Build the 'personal data' filter at run time from the PLAN_CONTEXT secret.

No personal figures are written in this public repo: the numbers to block are taken from the
secret itself, minus numbers that are public anyway (anything in config.json, round price levels,
small integers such as dates and percentages)."""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORDS = ["PLAN_CONTEXT", "你的持仓", "买入均价"]


def _public_numbers():
    try:
        txt = open(os.path.join(ROOT, "config.json"), encoding="utf-8").read()
    except OSError:
        return set()
    return {m.replace(",", "") for m in re.findall(r"\d[\d,]*\.?\d*", txt)}


def personal_numbers(plan=None):
    plan = os.environ.get("PLAN_CONTEXT", "") if plan is None else plan
    public = _public_numbers()
    out = set()
    for tok in re.findall(r"\d[\d,]*(?:\.\d+)?", plan):
        n = tok.replace(",", "").rstrip(".")
        if not n or n in public:
            continue
        if "." in n:
            if len(n.replace(".", "").lstrip("0")) < 3:   # 1.2, 0.5 ... too generic
                continue
        else:
            v = int(n)
            if v < 1000 or v % 500 == 0 or 1900 <= v <= 2100:   # small ints, round levels, years
                continue
        out.add(n)
    return out


def personal_re(plan=None):
    parts = [re.escape(w) for w in WORDS]
    for n in sorted(personal_numbers(plan), key=len, reverse=True):
        if "." in n:
            i, d = n.split(".")
        else:
            i, d = n, ""
        # allow thousands separators in the integer part: 52926 also matches 52,926
        ip = ",?".join(re.escape(c) for c in i) if len(i) > 3 else re.escape(i)
        parts.append(r"(?<![\d.])" + ip + (r"\." + re.escape(d) if d else "") + (r"(?![\d])" if not d else ""))
    return "|".join(parts)
