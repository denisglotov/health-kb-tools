#!/usr/bin/env python3
"""Render Health KB into a single self-contained HTML file with working internal links.

Output (inside health-kb-tools by default):
- build/health-kb.html (ready for browser viewing and Cmd+P -> Save as PDF)

Never reads or includes private.md.
"""

from __future__ import annotations

import argparse
import html
import os
import re
from datetime import datetime
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
DEFAULT_KB_DIR = Path(os.environ.get("HEALTH_KB_DIR", TOOLS_DIR.parent / "health-kb"))
DEFAULT_BUILD_DIR = TOOLS_DIR / "build"


def file_anchor_id(rel_posix: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", rel_posix).strip("-").lower()
    return f"file-{slug}"


def extract_title(md_text: str, fallback: str) -> str:
    for line in md_text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return fallback


RECORDS_LABELS = {
    "labs": "Архив: Лаборатория",
    "imaging": "Архив: Визуализация",
    "measurements": "Архив: Измерения и выгрузки",
    "consultations": "Архив: Консультации",
    "episodes": "Архив: Эпизоды",
}


def state_order_from_overview(state_dir: Path) -> list[str]:
    order = ["overview.md", "biomarkers.md"]
    overview = state_dir / "overview.md"
    if not overview.exists():
        return order
    seen = set(order)
    text = overview.read_text(encoding="utf-8")
    for match in re.finditer(r"\]\(([^)#]+?\.md)(?:#[^)]*)?\)", text):
        href = match.group(1).strip().removeprefix("./")
        if "/" in href or href in seen:
            continue
        seen.add(href)
        order.append(href)
    return order


def collect_sections(kb_dir: Path) -> list[tuple[str, list[Path]]]:
    def ordered(
        directory: Path, names: list[str] | None = None, reverse: bool = False
    ) -> list[Path]:
        if not directory.exists():
            return []
        existing = {p.name: p for p in directory.glob("*.md")}
        out: list[Path] = []
        for n in names or []:
            if n in existing:
                out.append(existing.pop(n))
        rest = sorted(existing.values(), reverse=reverse)
        out.extend(rest)
        return out

    state_dir = kb_dir / "state"
    overview_and_profile: list[Path] = []
    ov = state_dir / "overview.md"
    if ov.exists():
        overview_and_profile.append(ov)
    overview_and_profile.extend(ordered(kb_dir / "profile"))

    state_files = [
        p
        for p in ordered(state_dir, state_order_from_overview(state_dir))
        if p.name != "overview.md"
    ]

    protocol_files = ordered(kb_dir / "protocols")
    log_files = ordered(kb_dir / "logs", reverse=True)

    sections: list[tuple[str, list[Path]]] = [
        ("Обзор и профиль", overview_and_profile),
        ("Состояние и биомаркеры", state_files),
        ("Протоколы", protocol_files),
        ("Помесячные сводки (Logs)", log_files),
    ]

    records_dir = kb_dir / "records"
    if records_dir.exists():
        for subdir in sorted(p for p in records_dir.iterdir() if p.is_dir()):
            files = ordered(subdir)
            if files:
                label = RECORDS_LABELS.get(subdir.name, f"Архив: {subdir.name}")
                sections.append((label, files))

    return sections


def render_inline(text: str, current_file_rel: str, known_files: set[str]) -> str:
    # Protect inline code spans first
    code_spans: list[str] = []

    def save_code(m: re.Match[str]) -> str:
        idx = len(code_spans)
        code_spans.append(f"<code>{html.escape(m.group(1))}</code>")
        return f"\x00CODE{idx}\x00"

    text = re.sub(r"`([^`]+)`", save_code, text)

    # Protect <br> tags
    text = re.sub(r"<br\s*/?>", "\x00BR\x00", text, flags=re.IGNORECASE)

    # Extract Markdown links [label](href)
    links: list[str] = []

    def save_link(m: re.Match[str]) -> str:
        raw_label, raw_href = m.group(1), m.group(2).strip()
        label_html = render_inline(raw_label, current_file_rel, known_files)
        href_part = raw_href.split("#")[0]
        if raw_href.startswith(("http://", "https://", "mailto:")):
            target_href = html.escape(raw_href)
            link_html = f'<a href="{target_href}" target="_blank" rel="noopener">{label_html}</a>'
        else:
            base_dir = os.path.dirname(current_file_rel)
            resolved = os.path.normpath(os.path.join(base_dir, href_part)).replace("\\", "/")
            if resolved in known_files:
                anchor = file_anchor_id(resolved)
                link_html = f'<a href="#{anchor}" class="internal-link" title="{html.escape(resolved)}">{label_html}</a>'
            else:
                link_html = (
                    f'<span class="ext-path" title="{html.escape(raw_href)}">{label_html}</span>'
                )
        idx = len(links)
        links.append(link_html)
        return f"\x00LINK{idx}\x00"

    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", save_link, text)

    # Escape remaining HTML characters
    text = html.escape(text)

    # Bold **...**
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    # Italic _..._ (avoiding word_internal_underscores)
    text = re.sub(r"(?<![a-zA-Z0-9а-яА-ЯёЁ])_([^_]+)_(?![a-zA-Z0-9а-яА-ЯёЁ])", r"<em>\1</em>", text)

    # Restore links, <br>, and code spans
    for idx, link_html in enumerate(links):
        text = text.replace(f"\x00LINK{idx}\x00", link_html)
    text = text.replace("\x00BR\x00", "<br>")
    for idx, code_html in enumerate(code_spans):
        text = text.replace(f"\x00CODE{idx}\x00", code_html)

    return text


def parse_table_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [cell.strip() for cell in s.split("|")]


def is_table_sep(line: str) -> bool:
    s = line.strip()
    return bool(s.startswith("|") and s.endswith("|") and re.match(r"^\|[\s:|-]+\|$", s))


def parse_alignments(sep_line: str) -> list[str]:
    aligns: list[str] = []
    for c in parse_table_row(sep_line):
        if c.startswith(":") and c.endswith(":"):
            aligns.append("center")
        elif c.endswith(":"):
            aligns.append("right")
        else:
            aligns.append("left")
    return aligns


def render_markdown(md_text: str, current_file_rel: str, known_files: set[str]) -> str:
    lines = md_text.splitlines()
    out: list[str] = []
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # Horizontal rule
        if re.match(r"^-{3,}$", stripped):
            out.append("<hr>")
            i += 1
            continue

        # Heading
        hm = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if hm:
            level = len(hm.group(1))
            content = render_inline(hm.group(2), current_file_rel, known_files)
            out.append(f"<h{level}>{content}</h{level}>")
            i += 1
            continue

        # Table
        if (
            stripped.startswith("|")
            and stripped.endswith("|")
            and i + 1 < n
            and is_table_sep(lines[i + 1])
        ):
            headers = parse_table_row(stripped)
            aligns = parse_alignments(lines[i + 1])
            i += 2
            out.append('<div class="table-wrap"><table><thead><tr>')
            for col_idx, h in enumerate(headers):
                align = aligns[col_idx] if col_idx < len(aligns) else "left"
                out.append(
                    f'<th style="text-align:{align}">{render_inline(h, current_file_rel, known_files)}</th>'
                )
            out.append("</tr></thead><tbody>")
            while i < n and lines[i].strip().startswith("|") and lines[i].strip().endswith("|"):
                cells = parse_table_row(lines[i])
                out.append("<tr>")
                for col_idx, cell in enumerate(cells):
                    align = aligns[col_idx] if col_idx < len(aligns) else "left"
                    out.append(
                        f'<td style="text-align:{align}">{render_inline(cell, current_file_rel, known_files)}</td>'
                    )
                out.append("</tr>")
                i += 1
            out.append("</tbody></table></div>")
            continue

        # Lists (unordered or ordered, supporting 1 level of nesting)
        lm = re.match(r"^(\s*)([-*+]|\d+\.)\s+(.*)$", line)
        if lm:
            list_items: list[tuple[int, str, str]] = []
            while i < n:
                m_item = re.match(r"^(\s*)([-*+]|\d+\.)\s+(.*)$", lines[i])
                if not m_item:
                    break
                indent = len(m_item.group(1))
                marker = m_item.group(2)
                tag = "ol" if marker.endswith(".") else "ul"
                item_text = m_item.group(3).strip()
                # Check for task list checkbox
                if item_text.startswith("[ ] "):
                    item_html = '<input type="checkbox" disabled> ' + render_inline(
                        item_text[4:], current_file_rel, known_files
                    )
                elif item_text.startswith("[x] ") or item_text.startswith("[X] "):
                    item_html = '<input type="checkbox" checked disabled> ' + render_inline(
                        item_text[4:], current_file_rel, known_files
                    )
                else:
                    item_html = render_inline(item_text, current_file_rel, known_files)
                list_items.append((indent, tag, item_html))
                i += 1

            # Render potentially nested list
            root_tag = list_items[0][1]
            out.append(f"<{root_tag}>")
            sub_open: str | None = None
            for idx, (indent, tag, item_html) in enumerate(list_items):
                if indent >= 2:
                    if sub_open is None:
                        sub_open = tag
                        out.append(f"<{sub_open}>")
                    out.append(f"<li>{item_html}</li>")
                else:
                    if sub_open is not None:
                        out.append(f"</{sub_open}></li>")
                        sub_open = None
                    elif idx > 0:
                        out.append("</li>")
                    out.append(f"<li>{item_html}")
            if sub_open is not None:
                out.append(f"</{sub_open}>")
            out.append(f"</li></{root_tag}>")
            continue

        # Paragraph
        para_lines = [stripped]
        i += 1
        while i < n:
            nxt = lines[i].strip()
            if (
                not nxt
                or nxt.startswith("#")
                or re.match(r"^-{3,}$", nxt)
                or (nxt.startswith("|") and nxt.endswith("|"))
                or re.match(r"^(\s*)([-*+]|\d+\.)\s+", lines[i])
            ):
                break
            para_lines.append(nxt)
            i += 1
        para_html = render_inline(" ".join(para_lines), current_file_rel, known_files)
        out.append(f"<p>{para_html}</p>")

    return "\n".join(out)


def build_html(kb_dir: Path, build_dir: Path) -> tuple[Path, int, int]:
    sections = collect_sections(kb_dir)
    all_paths = [p for _, group in sections for p in group]
    known_files = {p.relative_to(kb_dir).as_posix() for p in all_paths}

    nav_parts: list[str] = []
    main_parts: list[str] = []

    for group_title, paths in sections:
        nav_parts.append(
            f'<div class="nav-group"><div class="nav-group-title">{html.escape(group_title)}</div><ul>'
        )
        for p in paths:
            assert p.name != "private.md", "Refusing to render private.md"
            rel = p.relative_to(kb_dir).as_posix()
            anchor = file_anchor_id(rel)
            md_text = p.read_text(encoding="utf-8")
            title = extract_title(md_text, p.stem)
            nav_parts.append(
                f'<li><a href="#{anchor}" data-search="{html.escape((title + " " + rel).lower())}">'
                f'<span class="nav-title">{html.escape(title)}</span>'
                f'<span class="nav-path">{html.escape(rel)}</span></a></li>'
            )
            body_html = render_markdown(md_text, rel, known_files)
            main_parts.append(
                f'<section class="doc-section" id="{anchor}">'
                f'<div class="doc-meta"><code>{html.escape(rel)}</code></div>'
                f"{body_html}"
                f"</section>"
            )
        nav_parts.append("</ul></div>")

    ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    html_doc = f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Health KB — Персональная база знаний о здоровье ({ts})</title>
<style>
:root {{
  --bg: #f8fafc;
  --surface: #ffffff;
  --text: #0f172a;
  --muted: #475569;
  --border: #e2e8f0;
  --accent: #2563eb;
  --accent-bg: #eff6ff;
  --code-bg: #f1f5f9;
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
  font-size: 14.5px;
  line-height: 1.55;
  color: var(--text);
  background: var(--bg);
}}
.layout {{
  display: flex;
  min-height: 100vh;
}}
.sidebar {{
  width: 310px;
  flex-shrink: 0;
  background: var(--surface);
  border-right: 1px solid var(--border);
  position: sticky;
  top: 0;
  height: 100vh;
  overflow-y: auto;
  padding: 16px 14px;
}}
.sidebar-header {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}}
.sidebar-header h1 {{
  font-size: 16px;
  margin: 0;
}}
.print-btn {{
  background: var(--accent);
  color: #fff;
  border: none;
  border-radius: 6px;
  padding: 5px 10px;
  font-size: 12px;
  cursor: pointer;
}}
.search-input {{
  width: 100%;
  padding: 7px 10px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 13px;
  margin-bottom: 12px;
}}
.nav-group {{ margin-bottom: 14px; }}
.nav-group-title {{
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--muted);
  margin-bottom: 4px;
  padding: 0 6px;
}}
.nav-group ul {{
  list-style: none;
  margin: 0;
  padding: 0;
}}
.nav-group li a {{
  display: block;
  padding: 5px 6px;
  border-radius: 5px;
  text-decoration: none;
  color: var(--text);
}}
.nav-group li a:hover {{
  background: var(--accent-bg);
  color: var(--accent);
}}
.nav-title {{
  display: block;
  font-size: 13px;
  font-weight: 500;
  line-height: 1.3;
}}
.nav-path {{
  display: block;
  font-size: 11px;
  color: var(--muted);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}}
.content {{
  flex: 1;
  min-width: 0;
  max-width: 1120px;
  margin: 0 auto;
  padding: 24px 32px 64px;
}}
.doc-section {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 22px 26px;
  margin-bottom: 24px;
  scroll-margin-top: 16px;
}}
.doc-meta {{
  font-size: 12px;
  color: var(--muted);
  margin-bottom: 6px;
}}
h1, h2, h3, h4 {{
  color: #0f172a;
  line-height: 1.3;
}}
h1 {{ font-size: 21px; margin: 0 0 14px; border-bottom: 2px solid var(--border); padding-bottom: 8px; }}
h2 {{ font-size: 16.5px; margin: 18px 0 10px; }}
h3 {{ font-size: 14.5px; margin: 14px 0 8px; }}
p, ul, ol {{ margin: 8px 0; }}
ul, ol {{ padding-left: 22px; }}
li {{ margin: 4px 0; }}
hr {{ border: none; border-top: 1px solid var(--border); margin: 16px 0; }}
code {{
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.9em;
  background: var(--code-bg);
  padding: 1px 5px;
  border-radius: 4px;
}}
a {{ color: var(--accent); text-decoration: none; }}
a:hover {{ text-decoration: underline; }}
.ext-path {{ color: var(--muted); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.92em; }}
.table-wrap {{
  overflow-x: auto;
  margin: 10px 0 14px;
}}
table {{
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}}
th, td {{
  border: 1px solid var(--border);
  padding: 6px 9px;
  vertical-align: top;
}}
th {{
  background: #f1f5f9;
  font-weight: 600;
}}
tr:nth-child(even) td {{
  background: #fcfdff;
}}
@media (max-width: 900px) {{
  .layout {{ flex-direction: column; }}
  .sidebar {{ width: 100%; height: auto; position: static; border-right: none; border-bottom: 1px solid var(--border); }}
  .content {{ padding: 16px; }}
}}
@media print {{
  body {{ background: #fff; font-size: 11.5px; }}
  .sidebar {{ display: none !important; }}
  .content {{ max-width: 100%; padding: 0; margin: 0; }}
  .doc-section {{ border: none; border-bottom: 1px solid #cbd5e1; border-radius: 0; padding: 12px 0; margin-bottom: 12px; page-break-inside: auto; }}
  tr {{ page-break-inside: avoid; }}
  h1, h2, h3 {{ page-break-after: avoid; }}
  .table-wrap {{ overflow: visible; }}
  table {{ font-size: 10.5px; }}
}}
</style>
</head>
<body>
<div class="layout">
  <aside class="sidebar">
    <div class="sidebar-header">
      <h1>Health KB</h1>
      <button class="print-btn" onclick="window.print()">Печать / PDF</button>
    </div>
    <div style="font-size:11.5px;color:var(--muted);margin-bottom:10px;">Сборка: {ts} ({len(all_paths)} докум.)</div>
    <input type="search" class="search-input" placeholder="Фильтр по разделам..." oninput="filterNav(this.value)">
    <nav id="toc">
      {"".join(nav_parts)}
    </nav>
  </aside>
  <main class="content">
    {"".join(main_parts)}
  </main>
</div>
<script>
function filterNav(q) {{
  const norm = q.trim().toLowerCase();
  document.querySelectorAll('#toc li').forEach(li => {{
    const a = li.querySelector('a');
    const hay = a.getAttribute('data-search') || '';
    li.style.display = (!norm || hay.includes(norm)) ? '' : 'none';
  }});
}}
</script>
</body>
</html>
"""
    build_dir.mkdir(parents=True, exist_ok=True)
    out_path = build_dir / "health-kb.html"
    out_path.write_text(html_doc, encoding="utf-8")

    # Verify all internal #file-... links exist as section IDs
    section_ids = set(re.findall(r'<section class="doc-section" id="([^"]+)"', html_doc))
    internal_hrefs = set(re.findall(r'href="#(file-[^"]+)"', html_doc))
    missing_anchors = internal_hrefs - section_ids
    assert not missing_anchors, f"Broken internal HTML anchors: {missing_anchors}"

    return out_path, len(all_paths), len(internal_hrefs)


def display_path(path: Path) -> str:
    try:
        return path.relative_to(TOOLS_DIR).as_posix()
    except ValueError:
        return str(path)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Render Health KB into a single self-contained HTML document."
    )
    parser.add_argument(
        "--kb-dir",
        type=Path,
        default=DEFAULT_KB_DIR,
        help=f"Path to health-kb repository (default: {DEFAULT_KB_DIR}).",
    )
    parser.add_argument(
        "--build-dir",
        type=Path,
        default=DEFAULT_BUILD_DIR,
        help=f"Output directory for rendered HTML (default: {DEFAULT_BUILD_DIR}).",
    )
    args = parser.parse_args()

    kb_dir = args.kb_dir.resolve()
    if not kb_dir.is_dir():
        raise SystemExit(f"Health KB directory not found: {kb_dir}")

    out_path, file_count, link_count = build_html(kb_dir, args.build_dir.resolve())
    size_kb = out_path.stat().st_size / 1024
    print(
        f"Rendered: {display_path(out_path)} "
        f"({file_count} files, {link_count} verified internal anchor targets, {size_kb:.1f} KB)"
    )


if __name__ == "__main__":
    main()
