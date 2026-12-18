#!/usr/bin/env python3
"""
Универсальная заготовка: Markdown-отчёт (таблица) -> самодостаточный HTML.

Ожидаемый формат MD (см. Templates/):
- # Заголовок
- строки метаданных: "- Ключ: значение"
- (опционально) "## Сводка..." и/или "## Итого по колонкам" (markdown-таблица)
- "## Дневные..." / любой раздел с markdown-таблицей данных
- Таблица данных: первая колонка — дата/ось X, остальные — числовые серии.

Использование:
  python scripts/md_to_web_report.py --input Input/report.md --output Output/report.html
  python scripts/md_to_web_report.py --input Input/report.md --output Output/ --scale auto

Параметры:
  --input        путь к .md файлу (обязательно)
  --output       путь к .html файлу или папке (по умолчанию: Output/<имя>.html)
  --scale        auto|linear|log (по умолчанию: auto)
  --window-days  сколько дней/точек видно в окне графика (по умолчанию: 90)
  --title        переопределить заголовок (по умолчанию: из # заголовка md)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
from pathlib import Path


def parse_number(raw: str):
    """Parse number from cell: spaces, NBSP, comma decimal."""
    s = raw.strip().replace("\u00a0", " ").replace(" ", "")
    if s == "" or s.lower() in {"-", "—", "n/a", "nan"}:
        return None
    # percent or currency suffixes
    s = re.sub(r"[₽$€%]", "", s).strip()
    # comma as decimal separator
    if re.match(r"^-?\d+,\d+$", s):
        s = s.replace(",", ".")
    # mixed "1 234,56" already handled; also "1234.56"
    if re.match(r"^-?\d+(\.\d+)?$", s):
        v = float(s)
        if v.is_integer():
            return int(v)
        return v
    # try to extract number
    m = re.search(r"-?\d+(?:[\.,]\d+)?", raw.replace("\u00a0", " ").replace(" ", ""))
    if m:
        s = m.group(0).replace(",", ".")
        v = float(s)
        return int(v) if v.is_integer() else v
    return None


def parse_md(path: Path):
    text = path.read_text(encoding="utf-8-sig")
    lines = text.splitlines()

    title = path.stem
    meta = []
    totals_table_html = ""
    data_headers = []
    data_rows = []

    # title
    for line in lines:
        m = re.match(r"^#\s+(.+?)\s*$", line)
        if m:
            title = m.group(1).strip()
            break

    # meta lines (- Key: Value) — только в шапке, до первого "## "
    for line in lines:
        if re.match(r"^##\s+", line):
            break
        m = re.match(r"^-\s+(.+?)\s*$", line)
        if m:
            meta.append(m.group(1).strip())

    # capture "## Сводка..." / "## Сводные..." section: paragraphs, lists, subheads, tables
    in_summary = False
    summary_heading = ""
    summary_blocks = []
    cur_table = []

    def flush_summary_table():
        nonlocal cur_table
        if cur_table:
            html = md_table_to_html(cur_table)
            if html:
                summary_blocks.append({"type": "table", "html": html})
            cur_table = []

    for line in lines:
        if re.match(r"^##\s+(Сводка|Сводн)", line, re.IGNORECASE):
            in_summary = True
            summary_heading = re.sub(r"^##\s+", "", line).strip()
            continue
        if not in_summary:
            continue
        if re.match(r"^##\s+", line):
            flush_summary_table()
            in_summary = False
            continue
        s = line.strip()
        if s.startswith("|"):
            cur_table.append(line)
            continue
        flush_summary_table()
        if not s:
            continue
        m = re.match(r"^#{3,}\s+(.+)$", s)
        if m:
            summary_blocks.append({"type": "h", "text": m.group(1).strip()})
            continue
        m = re.match(r"^[-*]\s+(.+)$", s)
        if m:
            summary_blocks.append({"type": "li", "text": m.group(1).strip()})
            continue
        summary_blocks.append({"type": "p", "text": s})
    flush_summary_table()

    # capture "## Итого по колонкам" as a small table (rendered above chart)
    in_totals = False
    totals_lines = []
    for line in lines:
        if re.match(r"^##\s+Итого по колонкам", line, re.IGNORECASE):
            in_totals = True
            totals_lines.append(line)
            continue
        if in_totals:
            if re.match(r"^##\s+", line):
                break
            if line.strip().startswith("|"):
                totals_lines.append(line)
            elif line.strip() == "":
                if totals_lines:
                    # keep scanning; allow one blank
                    pass
            else:
                # non-table text inside totals (ignore)
                pass
    if len(totals_lines) >= 2:
        totals_table_html = md_table_to_html(totals_lines[1:])

    # find main data table: last/longest markdown table with a date-like first column
    tables = extract_md_tables(lines)
    best = None
    for headers, rows in tables:
        if len(headers) < 2 or len(rows) < 2:
            continue
        # first column should look like date or sequential label
        date_like = 0
        for r in rows[:10]:
            if re.match(r"\d{2}\.\d{2}\.\d{4}", r[0].strip()) or re.match(r"\d{4}-\d{2}-\d{2}", r[0].strip()):
                date_like += 1
        score = len(rows) + date_like * 100
        # prefer tables whose headers are not the totals/summary table
        header_join = " ".join(headers).lower()
        if "показатель" in header_join and "значение" in header_join:
            score -= 1000
        if "колонка" in header_join and "итого" in header_join:
            score -= 1000
        if best is None or score > best[0]:
            best = (score, headers, rows)

    if best is None:
        raise ValueError("Не найдена таблица данных в md-файле.")

    _, data_headers, raw_rows = best
    # normalize rows
    for r in raw_rows:
        if len(r) < len(data_headers):
            r = r + [""] * (len(data_headers) - len(r))
        data_rows.append(r[: len(data_headers)])

    return {
        "title": title,
        "meta": meta,
        "summary_heading": summary_heading,
        "summary_blocks": summary_blocks,
        "totals_table_html": totals_table_html,
        "headers": data_headers,
        "rows": data_rows,
        "source_name": path.name,
    }


def extract_md_tables(lines):
    tables = []
    i = 0
    while i < len(lines):
        if line_is_table_row(lines[i]):
            block = []
            while i < len(lines) and line_is_table_row(lines[i]):
                block.append(lines[i])
                i += 1
            parsed = parse_table_block(block)
            if parsed:
                tables.append(parsed)
        else:
            i += 1
    return tables


def line_is_table_row(line: str) -> bool:
    s = line.strip()
    return s.startswith("|") and s.endswith("|") and "|" in s[1:-1]


def parse_table_block(block):
    if len(block) < 2:
        return None
    rows = [split_table_row(r) for r in block]
    # drop separator rows
    filtered = []
    for r in rows:
        if all(re.match(r"^:?-{3,}:?$", c.strip()) for c in r if c.strip() != ""):
            continue
        filtered.append(r)
    if len(filtered) < 2:
        return None
    headers = [c.strip() for c in filtered[0]]
    data = [[c.strip() for c in r] for r in filtered[1:]]
    # keep only rows with same-ish width
    data = [r for r in data if len(r) >= 2]
    return headers, data


def split_table_row(line: str):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def md_table_to_html(table_lines):
    # simple markdown table -> html
    parsed = parse_table_block(table_lines)
    if not parsed:
        return ""
    headers, rows = parsed
    thead = "<tr>" + "".join(f"<th>{escape_html(h)}</th>" for h in headers) + "</tr>"
    body = []
    for r in rows:
        tds = "".join(f"<td>{escape_html(c)}</td>" for c in r[:len(headers)])
        body.append(f"<tr>{tds}</tr>")
    return "<table class='mini'>" + "<thead>" + thead + "</thead><tbody>" + "".join(body) + "</tbody></table>"


def escape_html(s: str) -> str:
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def inline_md(s: str) -> str:
    """Минимальный инлайновый markdown: **жирный**, *курсив*, `код`."""
    t = escape_html(s)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"<em>\1</em>", t)
    t = re.sub(r"`(.+?)`", r"<code>\1</code>", t)
    return t


def render_summary_blocks(blocks):
    out = []
    in_ul = False
    for b in blocks:
        t = b.get("type")
        if t == "li":
            if not in_ul:
                out.append("<ul class='sumlist'>")
                in_ul = True
            out.append(f"<li>{inline_md(b.get('text', ''))}</li>")
            continue
        if in_ul:
            out.append("</ul>")
            in_ul = False
        if t == "h":
            out.append(f"<div class='sub'>{inline_md(b.get('text', ''))}</div>")
        elif t == "table":
            out.append(b.get("html", ""))
        else:
            out.append(f"<p class='sumtext'>{inline_md(b.get('text', ''))}</p>")
    if in_ul:
        out.append("</ul>")
    return "".join(out)


def detect_scale(rows, numeric_col_indexes, forced="auto"):
    if forced in ("linear", "log"):
        return forced
    has_neg = False
    min_pos = math.inf
    max_pos = -math.inf
    for row in rows:
        for idx in numeric_col_indexes:
            v = row.get("values", {}).get(idx)
            if v is None:
                continue
            if v < 0:
                has_neg = True
            if v > 0:
                if v < min_pos:
                    min_pos = v
                if v > max_pos:
                    max_pos = v
    if has_neg:
        return "linear"
    if not math.isfinite(min_pos) or not math.isfinite(max_pos) or min_pos <= 0:
        return "linear"
    ratio = max_pos / min_pos
    return "log" if ratio > 50 else "linear"


def build_data(parsed, forced_scale="auto"):
    headers = parsed["headers"]
    raw_rows = parsed["rows"]

    # identify numeric columns (all except first)
    numeric_cols = []
    for col_idx in range(1, len(headers)):
        # check if column has any numeric value
        any_num = False
        for r in raw_rows:
            if col_idx < len(r) and parse_number(r[col_idx]) is not None:
                any_num = True
                break
        if any_num:
            numeric_cols.append(col_idx)

    # prepare rows
    data_rows = []
    for r in raw_rows:
        x = r[0].strip()
        values = {}
        for idx in numeric_cols:
            values[idx] = parse_number(r[idx]) if idx < len(r) else None
        data_rows.append({"x": x, "values": values, "raw": r})

    scale = detect_scale(data_rows, numeric_cols, forced=forced_scale)

    # series defs
    series = []
    palette = [
        "#1f4e9c", "#c0392b", "#2e8b57", "#e67e22", "#16a085", "#8e44ad",
        "#7d3c98", "#2980b9", "#d35400", "#5d6d7e", "#b8860b", "#27ae60",
    ]
    for i, col_idx in enumerate(numeric_cols):
        series.append({
            "id": f"c{col_idx}",
            "name": headers[col_idx],
            "colIndex": col_idx,
            "color": palette[i % len(palette)],
        })

    # totals for numeric columns
    totals = {}
    for idx in numeric_cols:
        s = 0.0
        has = False
        for row in data_rows:
            v = row["values"].get(idx)
            if v is not None:
                s += float(v)
                has = True
        totals[idx] = s if has else None

    # build JS data array: [x, v1, v2, ...] in numeric_cols order
    js_rows = []
    for row in data_rows:
        arr = [row["x"]]
        for idx in numeric_cols:
            v = row["values"].get(idx)
            arr.append(v if v is not None else 0)
        js_rows.append(arr)

    return {
        "headers": headers,
        "numeric_cols": numeric_cols,
        "series": series,
        "js_rows": js_rows,
        "totals": totals,
        "scale": scale,
    }


def format_num(v):
    if v is None:
        return ""
    if isinstance(v, float) and math.isnan(v):
        return ""
    if abs(v - round(v)) < 1e-9:
        n = int(round(v))
        sign = "-" if n < 0 else ""
        s = str(abs(n))
        parts = []
        while s:
            parts.append(s[-3:])
            s = s[:-3]
        return sign + " ".join(reversed(parts))
    # decimal
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return s.replace(".", ",")


def render_html(parsed, data, window_days=90):
    title = parsed["title"]
    meta = parsed["meta"]
    totals_html = parsed["totals_table_html"]

    headers = parsed["headers"]
    numeric_cols = data["numeric_cols"]
    series = data["series"]
    js_rows = data["js_rows"]
    totals = data["totals"]
    scale = data["scale"]

    # totals line
    totals_items = []
    for idx in numeric_cols:
        name = headers[idx]
        val = totals.get(idx)
        totals_items.append(f"{escape_html(name)}: <b>{escape_html(format_num(val))}</b>")
    totals_inline = " · ".join(totals_items)

    # meta html
    meta_html = "".join(f"<div class='meta'>{escape_html(m)}</div>" for m in meta)

    # table header
    ths = [f"<th>{escape_html(headers[0])}</th>"]
    for s in series:
        ths.append(
            f"<th><label><input type='checkbox' class='tcol' data-col='{escape_html(s['id'])}' checked> "
            f"{escape_html(s['name'])}</label></th>"
        )
    thead_html = "<tr>" + "".join(ths) + "</tr>"

    # сводка: «Итого по колонкам» + параграфы/списки/подзаголовки/таблицы из раздела «## Сводка»
    summary_heading = parsed.get("summary_heading") or "Сводка"
    summary_blocks = parsed.get("summary_blocks") or []

    if totals_html:
        totals_inner = (
            "<div class='sub'>Итого по колонкам</div>" + totals_html
        )
    else:
        totals_inner = (
            "<div class='note' style='margin:8px 0 0 0;'><b>Итого по колонкам:</b> "
            + totals_inline +
            "</div>"
        )

    summary_block = (
        "<div class='card summary' style='margin:12px 16px 18px 16px;'>"
        f"<div class='note' style='margin:0 0 6px 0;'><b>{escape_html(summary_heading)}</b></div>"
        + render_summary_blocks(summary_blocks) + totals_inner +
        "</div>"
    )

    # JSON payloads
    data_json = json.dumps(js_rows, ensure_ascii=False)
    series_json = json.dumps(series, ensure_ascii=False)

    scale_note = (
        "Масштаб по оси Y — логарифмический."
        if scale == "log" else
        "Масштаб по оси Y — линейный."
    )

    html = f"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape_html(title)}</title>
<style>
body{{margin:0;background:#f3f3f3;font-family:Segoe UI,Arial,sans-serif;color:#222;}}
#toptext{{padding:10px 16px 6px 16px;max-width:calc(100% - 720px);}}
h1{{margin:0 0 6px 0;font-size:28px;font-weight:700;}}
h2{{margin:6px 0 4px 0;font-size:20px;font-weight:700;}}
.meta{{font-size:14px;margin:2px 0;}}
.note{{font-size:13px;margin:6px 0;color:#444;}}
.card{{background:#fff;border:1px solid #d8d8d8;border-radius:8px;padding:10px 12px;}}
.card.summary{{max-width:calc(100% - 720px);box-sizing:border-box;}}
.colg{{position:relative;padding:0 16px 12px 16px;}}
.gwrap{{display:flex;align-items:flex-start;max-width:100%;position:relative;}}
.yaxis{{width:72px;flex:0 0 72px;position:sticky;left:0;z-index:4;background:#f3f3f3;}}
.gchart{{flex:1;min-width:0;overflow-x:auto;overflow-y:hidden;border:1px solid #ddd;background:#fff;}}
.visor-shell{{position:absolute;top:0;bottom:0;left:72px;right:0;pointer-events:none;}}
.visor{{position:absolute;top:0;bottom:0;left:50%;width:1px;background:rgba(0,0,0,.55);z-index:5;}}
.visor-mark{{position:absolute;top:0;left:50%;transform:translateX(-50%);width:14px;height:14px;background:#a020f0;border-radius:50%;z-index:6;}}
.vlabel{{position:absolute;top:20px;left:50%;transform:translateX(-50%);background:rgba(160,32,240,.92);color:#fff;font:12px sans-serif;padding:2px 8px;border-radius:4px;white-space:nowrap;z-index:6;pointer-events:none;}}
#gc{{display:block;}}
#yaxis{{display:block;}}
.gbar{{display:flex;align-items:center;gap:8px;margin-top:6px;font-size:12px;color:#555;}}
.ghint{{color:#777;}}
#status{{font-size:12px;color:#777;margin:4px 0;}}
.colt{{position:fixed;right:16px;top:10px;width:680px;overflow:auto;border:1px solid #ccc;background:#fff;box-shadow:0 2px 10px rgba(0,0,0,.18);z-index:10;}}
table{{border-collapse:collapse;font-size:12px;width:100%;}}
th,td{{border:1px solid #ccc;padding:3px 6px;text-align:right;white-space:nowrap;}}
thead th{{background:#e6e6e6;position:sticky;top:0;z-index:2;box-shadow:0 1px 0 #bbb;}}
td:first-child, th:first-child{{text-align:left;}}
tr.active td{{background:#ffe9a8 !important;}}
tr.active td:first-child{{box-shadow:inset 3px 0 0 #f0a000;}}
th label{{cursor:pointer;user-select:none;font-weight:600;}}
.legend{{display:flex;flex-wrap:wrap;gap:6px 12px;margin:4px 0 6px 0;font-size:12px;}}
.legend label{{display:inline-flex;align-items:center;gap:4px;cursor:pointer;user-select:none;}}
.sw{{width:14px;height:3px;display:inline-block;border-radius:2px;}}
table.mini th, table.mini td{{font-size:12px;padding:3px 6px;white-space:normal;}}
table.mini{{width:100%;table-layout:fixed;}}
table.mini th, table.mini td{{overflow-wrap:anywhere;}}
table.mini th:last-child, table.mini td:last-child{{width:30%;}}
table.mini td:last-child, table.mini th:last-child{{text-align:right;}}
.sumtext{{margin:4px 0;font-size:14px;}}
.sub{{margin:8px 0 2px 0;font-size:14px;font-weight:600;}}
.sumlist{{margin:4px 0 4px 20px;padding:0;font-size:14px;}}
.sumlist li{{margin:1px 0;}}
@media (max-width:1200px){{
  #toptext{{max-width:100%;}}
  .card{{max-width:100% !important;}}
  .colt{{position:static;width:auto;max-height:35vh;margin:10px 16px;}}
  .yaxis{{position:static;}}
}}
</style>
</head>
<body>
<div id="toptext">
  <h1>{escape_html(title)}</h1>
  {meta_html}
</div>

<div class="colg">
  <div class="note">{scale_note}</div>
  <div class="gwrap">
    <div class="yaxis"><canvas id="yaxis"></canvas></div>
    <div class="gchart" id="gchart"><canvas id="gc"></canvas></div>
    <div class="visor-shell"><div class="visor-mark"></div><div class="visor" id="visor"></div><div class="vlabel" id="vlabel"></div></div>
  </div>
  <div class="legend" id="legend"></div>
  <div class="gbar"><span class="ghint">Горизонтальная прокрутка · в окне = {window_days} точек · ось Y слева фиксирована</span></div>
  <div id="status">...</div>
</div>

<div id="tbox" class="colt"><table>
  <thead>{thead_html}</thead>
  <tbody id="tb"></tbody>
</table></div>

{summary_block}

<script>
const DATA = {data_json};
const SERIES = {series_json};
const WINDOW_DAYS = {int(window_days)};
const FORCED_SCALE = "{scale}"; // 'linear' or 'log' chosen by script; can be 'linear'/'log'

const VISIBLE = {{}};
for(const s of SERIES) VISIBLE[s.id]=true;
let WINDOW_H = 460;
let STEP = 10, GC=null, GTB=null, TBOD=null, SYNC=0, SCROLL_HOOKED=false;

// высота графика подстраивается так, чтобы заголовок «Сводка» был виден без вертикальной прокрутки
function computeChartHeight(){{
  const top = document.getElementById('toptext');
  const topH = top ? top.getBoundingClientRect().height : 0;
  const note = document.querySelector('.colg > .note');
  const noteH = note ? note.getBoundingClientRect().height : 0;
  const legend = document.getElementById('legend');
  const legendH = legend ? legend.getBoundingClientRect().height : 0;
  const gbar = document.querySelector('.gbar');
  const gbarH = gbar ? gbar.getBoundingClientRect().height : 0;
  const status = document.getElementById('status');
  const statusH = status ? status.getBoundingClientRect().height : 0;
  const reserve = 135; // прокрутка графика + отступы внутри .colg + margin карточки + заголовок «Сводка» + запас
  const avail = window.innerHeight - topH - noteH - legendH - gbarH - statusH - reserve;
  return Math.max(280, Math.min(460, Math.round(avail)));
}}

function fmt(v){{
  if(v===null||v===undefined||Number.isNaN(v)) return '';
  const n = Number(v);
  if(Math.abs(n - Math.round(n)) < 1e-9){{
    const i = Math.round(n); const sign=i<0?'-':''; const s=String(Math.abs(i)).replace(/\\B(?=(\\d{{3}})+(?!\\d))/g,' ');
    return sign+s;
  }}
  return n.toFixed(2).replace(/\\.?0+$/,'').replace('.',',');
}}

function buildTable(){{
  const tb=document.getElementById("tb");
  let html="";
  for(let i=0;i<DATA.length;i++){{
    const r=DATA[i];
    let row = `<tr id="r${{i}}"><td>${{r[0]}}</td>`;
    for(let j=0;j<SERIES.length;j++){{ row += `<td>${{fmt(r[j+1])}}</td>`; }}
    row += `</tr>`;
    html += row;
  }}
  tb.innerHTML = html;
}}

function buildLegend(){{
  const el=document.getElementById("legend");
  el.innerHTML = SERIES.map(s =>
    `<label><input type="checkbox" data-sid="${{s.id}}" ${{VISIBLE[s.id]?'checked':''}}>`+
    `<span class="sw" style="background:${{s.color}}"></span>${{s.name}}</label>`
  ).join("");
  el.querySelectorAll('input[type=checkbox]').forEach(cb=>{{
    cb.addEventListener('change', e=>{{
      VISIBLE[e.target.dataset.sid]=e.target.checked;
      const tcb = document.querySelector('.tcol[data-col="'+e.target.dataset.sid+'"]');
      if(tcb) tcb.checked = e.target.checked;
      drawGraph();
    }});
  }});
}}

function bindTableHeaderChecks(){{
  document.querySelectorAll('.tcol').forEach(cb=>{{
    cb.addEventListener('change', e=>{{
      const id = e.target.dataset.col;
      VISIBLE[id]=e.target.checked;
      const lcb = document.querySelector('#legend input[data-sid="'+id+'"]');
      if(lcb) lcb.checked = e.target.checked;
      drawGraph();
    }});
  }});
}}

function niceStep(range, targetTicks){{
  if(range <= 0 || !isFinite(range)) return 1;
  const rough = range / targetTicks;
  const pow = Math.pow(10, Math.floor(Math.log10(rough)));
  const frac = rough / pow;
  let nice;
  if(frac <= 1) nice = 1;
  else if(frac <= 2) nice = 2;
  else if(frac <= 5) nice = 5;
  else nice = 10;
  return nice * pow;
}}

function fmtAxis(v){{
  const n = Number(v);
  const abs = Math.abs(n);
  if(abs >= 1000000) return (n/1000000).toFixed(1).replace('.', ',') + 'M';
  if(abs >= 1000) return (n/1000).toFixed(abs >= 10000 ? 0 : 1).replace('.', ',') + 'k';
  if(Math.abs(n - Math.round(n)) < 1e-9) return String(Math.round(n));
  return n.toFixed(1).replace('.', ',');
}}

function pickScale(series){{
  // авто-правило: отрицательные -> linear; только положительные -> log если max/min_nonzero > 50
  let hasNeg = false, minPos = Infinity, maxPos = -Infinity;
  for(const s of series){{
    for(let i=0;i<DATA.length;i++){{
      const v = Number(DATA[i][s.colIndex0]);
      if(!isFinite(v)) continue;
      if(v < 0) hasNeg = true;
      if(v > 0){{ if(v < minPos) minPos = v; if(v > maxPos) maxPos = v; }}
    }}
  }}
  if(FORCED_SCALE === 'linear' || FORCED_SCALE === 'log') return {{mode: FORCED_SCALE, minPos, maxPos, hasNeg}};
  if(hasNeg) return {{mode:'linear', minPos, maxPos, hasNeg}};
  if(!isFinite(minPos) || !isFinite(maxPos)) return {{mode:'linear', minPos, maxPos, hasNeg}};
  const ratio = maxPos / minPos;
  return {{mode: (ratio > 50 ? 'log' : 'linear'), ratio, minPos, maxPos, hasNeg}};
}}

function drawGraph(){{
  const gc=document.getElementById("gc"), ya=document.getElementById("yaxis");
  const dpr=window.devicePixelRatio||1;
  const padL=0, padR=10, padT=16, padB=76;
  WINDOW_H = computeChartHeight();
  const H=WINDOW_H, plotHc=H-padT-padB;
  const series=SERIES.filter(s=>VISIBLE[s.id]).map(s=>({{...s, colIndex0: 1 + SERIES.indexOf(s)}}));
  // colIndex0 is position in DATA row (0=x)
  // fix: recompute by id
  const series2 = SERIES.filter(s=>VISIBLE[s.id]).map(s=>{{
    const idx = SERIES.findIndex(x=>x.id===s.id);
    return {{...s, colIndex0: 1 + idx}};
  }});
  const use = series2;
  const scale = pickScale(use);

  if(scale.mode === 'log'){{
    let minPos = Infinity, maxPos = -Infinity;
    for(const s of use){{ for(let i=0;i<DATA.length;i++){{ const v=Number(DATA[i][s.colIndex0]); if(v>0){{ if(v<minPos) minPos=v; if(v>maxPos) maxPos=v; }} }} }}
    if(!isFinite(minPos) || !isFinite(maxPos)){{ minPos=1; maxPos=10; }}
    const lo = Math.pow(10, Math.floor(Math.log10(minPos)));
    const hi = Math.pow(10, Math.ceil(Math.log10(maxPos)));
    const ylog=(v)=>{{ const vv=Math.max(v, lo); return padT + plotHc * (1 - (Math.log10(vv)-Math.log10(lo)) / (Math.log10(hi)-Math.log10(lo) || 1)); }};

    const YW=72;
    ya.width=YW*dpr; ya.height=H*dpr; ya.style.width=YW+"px"; ya.style.height=H+"px";
    const ay=ya.getContext("2d"); ay.setTransform(dpr,0,0,dpr,0,0);
    ay.clearRect(0,0,YW,H); ay.font="11px sans-serif";
    for(let p=lo; p<=hi; p*=10){{
      const y=ylog(p); if(y < padT-5 || y > padT+plotHc+5) continue;
      ay.strokeStyle="#999"; ay.beginPath(); ay.moveTo(YW-8,y); ay.lineTo(YW,y); ay.stroke();
      ay.fillStyle="#333"; ay.textAlign="right"; ay.fillText(fmtAxis(p), YW-10, y+4);
    }}

    const gchart = document.getElementById('gchart');
    const wWin = Math.max(640, gchart.clientWidth);
    const step = Math.max(6, wWin / WINDOW_DAYS);
    const W = Math.max(wWin, Math.round(step*(DATA.length-1)) + padR + 20);
    gc.width=W*dpr; gc.height=H*dpr; gc.style.width=W+"px"; gc.style.height=H+"px";
    const cx=gc.getContext("2d"); cx.setTransform(dpr,0,0,dpr,0,0);
    cx.clearRect(0,0,W,H);
    const x=(i)=>padL + i*step;

    for(let p=lo; p<=hi; p*=10){{
      const y=ylog(p); if(y < padT-5 || y > padT+plotHc+5) continue;
      cx.strokeStyle="#d8d8d8"; cx.lineWidth=1; cx.beginPath(); cx.moveTo(padL,y); cx.lineTo(W-padR,y); cx.stroke();
      for(let k=2;k<=9;k++){{ const v=p*k; if(v>hi) break; const yy=ylog(v); if(yy<padT||yy>padT+plotHc) continue; cx.strokeStyle="#efefef"; cx.beginPath(); cx.moveTo(padL,yy); cx.lineTo(W-padR,yy); cx.stroke(); }}
    }}
    cx.strokeStyle="#888"; cx.lineWidth=1; cx.beginPath(); cx.moveTo(padL,padT); cx.lineTo(padL,padT+plotHc); cx.lineTo(W-padR,padT+plotHc); cx.stroke();

    for(const s of use){{
      cx.strokeStyle=s.color; cx.lineWidth=1.8; cx.lineJoin="round"; cx.beginPath();
      let started=false;
      for(let i=0;i<DATA.length;i++){{
        const v = Number(DATA[i][s.colIndex0]);
        const yy=ylog(v>0 ? v : lo);
        const xx=x(i);
        if(!started){{ cx.moveTo(xx,yy); started=true; }} else {{ cx.lineTo(xx,yy); }}
      }}
      cx.stroke();
    }}

    cx.fillStyle="#666"; cx.font="12px sans-serif"; cx.textAlign="left";
    const seen={{}};
    for(let i=0;i<DATA.length;i++){{ const m=String(DATA[i][0]).slice(3); if(seen[m]) continue; seen[m]=1; cx.fillText(m, x(i)+2, padT+plotHc+66); }}
    document.getElementById("status").textContent="Точек: "+DATA.length+" | окно: "+WINDOW_DAYS+" | ось Y (логарифмическая): "+fmtAxis(lo)+" .. "+fmtAxis(hi);
    STEP=step; GC=document.getElementById("gchart"); GTB=document.getElementById("tbox"); TBOD=document.getElementById("tb");
    initSync(); highlight(idxAtCenter()); return;
  }}

  // linear
  let minV = Infinity, maxV = -Infinity;
  for(const s of use){{ for(let i=0;i<DATA.length;i++){{ const v=Number(DATA[i][s.colIndex0]); if(isFinite(v)){{ if(v<minV) minV=v; if(v>maxV) maxV=v; }} }} }}
  if(!isFinite(minV) || !isFinite(maxV)){{ minV=0; maxV=1; }}
  if(minV===maxV){{ minV-=1; maxV+=1; }}
  const hasNeg = minV < 0;
  if(minV > 0) minV = 0;
  if(maxV < 0) maxV = 0;
  const span = maxV - minV;
  if(hasNeg) minV -= span*0.08; else minV = 0;
  maxV += span*0.08;
  const stepY = niceStep(maxV-minV, 8);
  const yMin = hasNeg ? Math.floor(minV/stepY)*stepY : 0;
  const yMax = Math.ceil(maxV/stepY)*stepY;
  const yTo = (v)=> padT + plotHc * (1 - (v - yMin) / (yMax - yMin || 1));

  const YW=72;
  ya.width=YW*dpr; ya.height=H*dpr; ya.style.width=YW+"px"; ya.style.height=H+"px";
  const ay=ya.getContext("2d"); ay.setTransform(dpr,0,0,dpr,0,0);
  ay.clearRect(0,0,YW,H); ay.font="11px sans-serif";
  for(let v=yMin; v<=yMax + stepY*0.5; v+=stepY){{
    const y=yTo(v); if(y < padT-5 || y > padT+plotHc+5) continue;
    ay.strokeStyle="#999"; ay.beginPath(); ay.moveTo(YW-8,y); ay.lineTo(YW,y); ay.stroke();
    ay.fillStyle="#333"; ay.textAlign="right"; ay.fillText(fmtAxis(v), YW-10, y+4);
  }}

  const gchart = document.getElementById('gchart');
  const wWin = Math.max(640, gchart.clientWidth);
  const step = Math.max(6, wWin / WINDOW_DAYS);
  const W = Math.max(wWin, Math.round(step*(DATA.length-1)) + padR + 20);
  gc.width=W*dpr; gc.height=H*dpr; gc.style.width=W+"px"; gc.style.height=H+"px";
  const cx=gc.getContext("2d"); cx.setTransform(dpr,0,0,dpr,0,0);
  cx.clearRect(0,0,W,H);
  const x=(i)=>padL + i*step;

  for(let v=yMin; v<=yMax + stepY*0.5; v+=stepY){{
    const y=yTo(v); if(y < padT-5 || y > padT+plotHc+5) continue;
    const isZero = Math.abs(v) < stepY*0.001;
    cx.strokeStyle = isZero ? "#888" : "#d8d8d8"; cx.lineWidth = isZero ? 1.2 : 1;
    cx.beginPath(); cx.moveTo(padL,y); cx.lineTo(W-padR,y); cx.stroke();
  }}
  cx.strokeStyle="#888"; cx.lineWidth=1; cx.beginPath(); cx.moveTo(padL,padT); cx.lineTo(padL,padT+plotHc); cx.lineTo(W-padR,padT+plotHc); cx.stroke();

  for(const s of use){{
    cx.strokeStyle=s.color; cx.lineWidth=1.8; cx.lineJoin="round"; cx.beginPath();
    let started=false;
    for(let i=0;i<DATA.length;i++){{
      const v = Number(DATA[i][s.colIndex0]);
      const yy=yTo(v), xx=x(i);
      if(!started){{ cx.moveTo(xx,yy); started=true; }} else {{ cx.lineTo(xx,yy); }}
    }}
    cx.stroke();
  }}

  cx.fillStyle="#666"; cx.font="12px sans-serif"; cx.textAlign="left";
  const seen={{}};
  for(let i=0;i<DATA.length;i++){{ const m=String(DATA[i][0]).slice(3); if(seen[m]) continue; seen[m]=1; cx.fillText(m, x(i)+2, padT+plotHc+66); }}
  document.getElementById("status").textContent="Точек: "+DATA.length+" | окно: "+WINDOW_DAYS+" | ось Y (линейная): "+fmtAxis(yMin)+" .. "+fmtAxis(yMax);
  STEP=step; GC=document.getElementById("gchart"); GTB=document.getElementById("tbox"); TBOD=document.getElementById("tb");
  initSync(); highlight(idxAtCenter());
}}

function fitTable(){{
  const box=document.getElementById("tbox"); if(!box) return;
  const maxH = Math.max(160, Math.min(window.innerHeight - 40, 294));
  box.style.maxHeight = maxH + 'px';
  if(window.innerWidth > 1200){{ box.style.top = '10px'; }} else {{ box.style.top = ''; }}
}}
window.addEventListener("load", function(){{ fitTable(); drawGraph(); setTimeout(function(){{ fitTable(); drawGraph(); }}, 60); }});
window.addEventListener("resize", function(){{ fitTable(); drawGraph(); }});

function initSync(){{
  if(SCROLL_HOOKED || !GC || !GTB || !TBOD) return;
  SCROLL_HOOKED=true;
  GC.addEventListener("scroll", onGraphScroll, {{passive:true}});
  GTB.addEventListener("scroll", onTableScroll, {{passive:true}});
  highlight(idxAtCenter());
}}
function idxAtCenter(){{
  const cpx = GC.scrollLeft + GC.clientWidth/2;
  return Math.max(0, Math.min(DATA.length-1, Math.round(cpx/STEP)));
}}
function highlight(i){{
  const old=document.querySelector("tr.active"); if(old) old.classList.remove("active");
  const row=document.getElementById("r"+i); if(row) row.classList.add("active");
  const vl=document.getElementById("vlabel"); if(vl&&DATA[i]) vl.textContent=DATA[i][0];
}}
function releaseSync(){{ setTimeout(function(){{ SYNC=0; }},0); }}
function onGraphScroll(){{
  if(SYNC) return;
  const i=idxAtCenter(); highlight(i); SYNC=1;
  const row=document.getElementById("r"+i);
  if(row && GTB){{
    const boxR=GTB.getBoundingClientRect();
    const rowR=row.getBoundingClientRect();
    const target = GTB.scrollTop + (rowR.top - boxR.top) - (GTB.clientHeight/2 - rowR.height/2);
    GTB.scrollTop = Math.max(0, target);
  }}
  releaseSync();
}}
function onTableScroll(){{
  if(SYNC) return;
  const rows=TBOD.children; if(!rows||!rows.length) return;
  const boxR=GTB.getBoundingClientRect();
  const cSelf = GTB.scrollTop + GTB.clientHeight/2;
  for(let i=0;i<rows.length;i++){{
    const rTop = rows[i].getBoundingClientRect().top - boxR.top + GTB.scrollTop;
    const rBot = rTop + rows[i].offsetHeight;
    if(cSelf>=rTop && cSelf<=rBot){{
      highlight(i); SYNC=1;
      GC.scrollLeft = Math.max(0, i*STEP - GC.clientWidth/2);
      releaseSync(); break;
    }}
  }}
}}

buildTable();
buildLegend();
bindTableHeaderChecks();
</script>
</body>
</html>"""
    return html


def main():
    ap = argparse.ArgumentParser(description="Преобразовать md-отчёт в HTML (график + таблица).")
    ap.add_argument("--input", required=True, help="Путь к .md файлу")
    ap.add_argument("--output", help="Путь к .html файлу или папке Output/")
    ap.add_argument("--scale", choices=["auto", "linear", "log"], default="auto")
    ap.add_argument("--window-days", type=int, default=90)
    ap.add_argument("--title", help="Переопределить заголовок")
    args = ap.parse_args()

    inp = Path(args.input)
    if not inp.exists():
        raise SystemExit(f"Файл не найден: {inp}")

    parsed = parse_md(inp)
    if args.title:
        parsed["title"] = args.title
    data = build_data(parsed, forced_scale=args.scale)

    if args.output:
        out = Path(args.output)
        if out.exists() and out.is_dir():
            out = out / (inp.stem + ".html")
        elif str(args.output).endswith(("/", "\\")):
            out.mkdir(parents=True, exist_ok=True)
            out = out / (inp.stem + ".html")
    else:
        out_dir = Path("Output")
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / (inp.stem + ".html")

    out.parent.mkdir(parents=True, exist_ok=True)
    html = render_html(parsed, data, window_days=args.window_days)
    out.write_text(html, encoding="utf-8")
    print(f"OK: {out}")
    print(f"scale={data['scale']} rows={len(data['js_rows'])} series={len(data['series'])}")


if __name__ == "__main__":
    main()
