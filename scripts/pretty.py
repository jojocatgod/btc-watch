#!/usr/bin/env python3
"""Convert a plain-text btc-watch report (template 1/2/3) into GitHub Markdown
so that Issue pages and notification emails render with normal fonts,
headings, tables and wrapping."""
import re

TABLE_SECTIONS = ("大资金流向", "资金流向")
SEP = re.compile(r"^[━─=\-]{6,}$")
SPLIT = re.compile(r"[　\s]{2,}|　+")


def _cells(line):
    parts = [p for p in SPLIT.split(line.strip()) if p]
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], " ".join(parts[1:])


def to_markdown(report: str) -> str:
    lines = [l.rstrip() for l in report.strip().splitlines()]
    lines = [l for l in lines if not l.strip().startswith("```")]
    if not lines:
        return ""
    out = []
    title = lines[0].strip()
    out.append(f"## {title}")
    section = ""
    table_open = False

    def close_table():
        nonlocal table_open
        if table_open:
            out.append("")
            table_open = False

    for raw in lines[1:]:
        s = raw.strip()
        if not s or SEP.match(s):
            close_table()
            continue
        if s.startswith("▌"):
            close_table()
            section = s[1:].strip()
            out.append(f"\n### {section}")
            continue
        if s.startswith("⚠️ 未取得") or s.startswith("⚠ 未取得"):
            close_table()
            out.append(f"\n> {s}")
            continue
        if s.startswith("来源"):
            close_table()
            out.append(f"\n<sub>{s}</sub>")
            continue
        if s.startswith("→"):
            close_table()
            text = s.lstrip("→").strip()
            if section.startswith("结论"):
                out.append(f"- 👉 **{text}**")
            else:
                out.append(f"\n**→ {text}**")
            continue
        if s.startswith(("•", "・")):
            close_table()
            out.append(f"- {s.lstrip('•・').strip()}")
            continue
        if s[:1] in ("✅", "❌"):
            close_table()
            m = re.match(r"^(✅|❌)\s*([①②③④⑤⑥]\s*\S+)\s*(.*)$", s)
            if m:
                out.append(f"- {m.group(1)} **{m.group(2)}**　{m.group(3)}")
            else:
                out.append(f"- {s}")
            continue
        if section.startswith(TABLE_SECTIONS):
            name, value = _cells(s)
            if not table_open:
                out.append("\n| 项目 | 数据 |\n|---|---|")
                table_open = True
            value = value.replace("|", "｜")
            out.append(f"| **{name}** | {value} |")
            continue
        # template 1 rows (emoji-led) and generic lines
        out.append(f"- {s}" if section else s)
    close_table()
    return "\n".join(out).strip() + "\n"


if __name__ == "__main__":
    import sys
    print(to_markdown(sys.stdin.read()))
