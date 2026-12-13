#!/usr/bin/env python3
"""Bundle Health KB into primary and extra context files for cloud LLMs.

Outputs in build/ (inside health-kb-tools by default):
- health-kb-primary.md: state/, profile/, protocols/, latest log(s)
- health-kb-extra.md: older logs/ and records/ (excluding measurements/*-export.md)
(If an output file exists and its content changed, it is rotated to *.prev.md.)

Never reads or includes private.md.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
DEFAULT_KB_DIR = Path(os.environ.get("HEALTH_KB_DIR", TOOLS_DIR.parent / "health-kb"))
DEFAULT_BUILD_DIR = TOOLS_DIR / "build"

MIN_RECENT_LOG_CHARS = 4500
ROOT_EXCLUDED_FILES = {"AGENTS.md", "README.md", "private.md"}


def is_excluded_measurement_export(path: Path) -> bool:
    return path.parent.name == "measurements" and path.name.endswith("-export.md")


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


def ordered_files(directory: Path, preferred_names: list[str] | None = None) -> list[Path]:
    if not directory.exists():
        return []
    existing = {p.name: p for p in directory.glob("*.md")}
    result: list[Path] = []
    for name in preferred_names or []:
        if name in existing:
            result.append(existing.pop(name))
    for name in sorted(existing):
        result.append(existing[name])
    return result


def collect_file_groups(kb_dir: Path, recent_logs_count: int = 1) -> tuple[list[Path], list[Path]]:
    state_dir = kb_dir / "state"
    state_files = ordered_files(state_dir, state_order_from_overview(state_dir))
    profile_files = ordered_files(kb_dir / "profile")
    protocol_files = ordered_files(kb_dir / "protocols")

    logs_dir = kb_dir / "logs"
    all_logs = sorted(logs_dir.glob("*.md")) if logs_dir.exists() else []
    if recent_logs_count > 0 and all_logs:
        take = min(recent_logs_count, len(all_logs))
        if (
            take < len(all_logs)
            and sum(len(p.read_text(encoding="utf-8")) for p in all_logs[-take:])
            < MIN_RECENT_LOG_CHARS
        ):
            take += 1
        recent_logs = all_logs[-take:]
        older_logs = all_logs[:-take]
    else:
        recent_logs = []
        older_logs = all_logs

    # Primary order: overview first, then profile, then rest of state, protocols, recent logs
    primary: list[Path] = []
    overview = state_dir / "overview.md"
    if overview in state_files:
        primary.append(overview)
    primary.extend(profile_files)
    primary.extend([f for f in state_files if f != overview])
    primary.extend(protocol_files)
    primary.extend(recent_logs)

    # Extra order: older logs, then records by category
    extra: list[Path] = list(older_logs)
    records_dir = kb_dir / "records"
    if records_dir.exists():
        for subdir in sorted(p for p in records_dir.iterdir() if p.is_dir()):
            extra.extend(
                p for p in sorted(subdir.glob("*.md")) if not is_excluded_measurement_export(p)
            )

    return primary, extra


def find_unbundled_files(kb_dir: Path, bundled: list[Path]) -> list[str]:
    bundled_set = set(bundled)
    unexpected: list[str] = []
    for path in sorted(kb_dir.rglob("*.md")):
        rel = path.relative_to(kb_dir)
        if ".git" in rel.parts or path in bundled_set:
            continue
        if len(rel.parts) == 1 and path.name in ROOT_EXCLUDED_FILES:
            continue
        if (
            len(rel.parts) == 3
            and rel.parts[0] == "records"
            and is_excluded_measurement_export(path)
        ):
            continue
        unexpected.append(rel.as_posix())
    return unexpected


def rel_path(path: Path, kb_dir: Path) -> str:
    return path.relative_to(kb_dir).as_posix()


def compact_table_separators(md_text: str) -> str:
    out_lines: list[str] = []
    for line in md_text.splitlines():
        s = line.strip()
        if s.startswith("|") and s.endswith("|") and re.match(r"^\|[\s:|-]+\|$", s) and "-" in s:
            cols = len(s[1:-1].split("|"))
            out_lines.append("|" + "-|" * cols)
        else:
            out_lines.append(line)
    return "\n".join(out_lines)


def format_file_block(path: Path, kb_dir: Path, compact_tables: bool = False) -> str:
    rel = rel_path(path, kb_dir)
    assert path.name != "private.md", "Refusing to bundle private.md"
    content = path.read_text(encoding="utf-8").strip()
    if compact_tables:
        content = compact_table_separators(content)
    return f"<!-- FILE: {rel} -->\n{content}\n"


def summarize_extra_files(extra_files: list[Path], kb_dir: Path) -> str:
    grouped: dict[str, list[str]] = {}
    for p in extra_files:
        rel = p.relative_to(kb_dir)
        parent = rel.parent.as_posix()
        grouped.setdefault(parent, []).append(p.name)
    return "\n".join(f"- `{parent}/`: {', '.join(files)}" for parent, files in grouped.items())


def build_primary_bundle(
    primary_files: list[Path], extra_files: list[Path], kb_dir: Path, ts_label: str
) -> str:
    extra_summary = summarize_extra_files(extra_files, kb_dir)
    header = (
        f"# База знаний о здоровье — основная часть (Primary Context, {ts_label})\n\n"
        "Цель базы: систематизация медицинских данных и показателей образа жизни для комплексного подхода "
        "при ответах на вопросы, планировании улучшения здоровья и достижения lifestyle-целей.\n\n"
        "## Инструкции для модели\n\n"
        "- Это основной контекст (`state/`, `profile/`, `protocols/` и актуальные помесячные сводки `logs/`).\n"
        "- **Не додумывай недостающие факты:** если для ответа нужны отсутствующие здесь детали от пользователя или первичные записи из архива (`records/` и старые `logs/`), явно спроси пользователя или попроси приложить второй файл `health-kb-extra.md`.\n"
        "- Разграничивай измерения, слова пациента, врачебные заключения и собственные предположения (`[гипотеза]`). Повторять шаблонные медицинские дисклеймеры («не назначение врача», «подлежит согласованию с врачом») не нужно.\n"
        "- Каждый исходный файл начинается с маркера `<!-- FILE: ... -->`. Если пользователь просит внести изменения в базу, сгенерируй `git diff` (unified patch) по этим путям (компактные таблицы `| a | b |` без пробельного выравнивания, абзацы и пункты списков в одну строку).\n\n"
        "### Файлы во втором документе (`extra` — прикладывается по запросу)\n"
        f"{extra_summary}\n\n"
        "---\n\n"
    )
    body = "\n".join(format_file_block(p, kb_dir, compact_tables=True) for p in primary_files)
    return header + body


def build_extra_bundle(extra_files: list[Path], kb_dir: Path, ts_label: str) -> str:
    extra_summary = summarize_extra_files(extra_files, kb_dir)
    header = (
        f"# База знаний о здоровье — архив первичных записей и старых логов (Extra Context, {ts_label})\n\n"
        "Дополнительная часть базы знаний (`records/` и ранние помесячные сводки `logs/`). "
        "Используется совместно с `health-kb-primary.md`.\n\n"
        "### Содержание (`extra`)\n"
        f"{extra_summary}\n\n"
        "---\n\n"
    )
    body = "\n".join(format_file_block(p, kb_dir, compact_tables=True) for p in extra_files)
    return header + body


def strip_header_ts(md_text: str) -> str:
    """Remove the generation timestamp from the top H1 header for content comparison."""
    return re.sub(
        r"^(# .+ \([^,]+), \d{4}-\d{2}-\d{2} \d{2}:\d{2}\)",
        r"\1)",
        md_text,
        count=1,
    )


def display_path(path: Path) -> str:
    try:
        return path.relative_to(TOOLS_DIR).as_posix()
    except ValueError:
        return str(path)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Bundle Health KB into primary and extra Markdown files."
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
        help=f"Output directory for built bundles (default: {DEFAULT_BUILD_DIR}).",
    )
    parser.add_argument(
        "--recent-logs",
        type=int,
        default=1,
        help="Number of most recent monthly log files to include in primary (default: 1).",
    )
    args = parser.parse_args()

    kb_dir = args.kb_dir.resolve()
    if not kb_dir.is_dir():
        raise SystemExit(f"Health KB directory not found: {kb_dir}")

    build_dir = args.build_dir.resolve()
    build_dir.mkdir(parents=True, exist_ok=True)
    ts_label = datetime.now().strftime("%Y-%m-%d %H:%M")

    primary_files, extra_files = collect_file_groups(kb_dir, recent_logs_count=args.recent_logs)
    bundled_files = primary_files + extra_files
    assert len(set(bundled_files)) == len(bundled_files), "Duplicate file across primary/extra"
    unbundled = find_unbundled_files(kb_dir, bundled_files)

    primary_text = build_primary_bundle(primary_files, extra_files, kb_dir, ts_label)
    extra_text = build_extra_bundle(extra_files, kb_dir, ts_label)

    primary_out = build_dir / "health-kb-primary.md"
    extra_out = build_dir / "health-kb-extra.md"

    for path, text in [(primary_out, primary_text), (extra_out, extra_text)]:
        if path.exists() and strip_header_ts(path.read_text(encoding="utf-8")) != strip_header_ts(
            text
        ):
            path.replace(path.with_suffix(".prev.md"))
        path.write_text(text, encoding="utf-8")

    for name, path, files, text in [
        ("Primary", primary_out, primary_files, primary_text),
        ("Extra", extra_out, extra_files, extra_text),
    ]:
        chars = len(text)
        lines = text.count("\n")
        approx_tokens = chars // 3
        print(
            f"{name:7s}: {display_path(path)} "
            f"({len(files)} files, {lines} lines, {chars:,} chars, ~{approx_tokens:,} tokens)"
        )

    if unbundled:
        print(
            f"Warning: {len(unbundled)} unbundled .md file(s) in {kb_dir}:",
            file=sys.stderr,
        )
        for rel in unbundled:
            print(f"  - {rel}", file=sys.stderr)


if __name__ == "__main__":
    main()
