#!/usr/bin/env python3
"""Собирает reports/report.html по скиллу html-report из .opencode/skills/.

Запуск из корня репозитория:  python3 scripts/build_report.py
Числа берутся только из data/processed/*.csv, адреса источников
и даты выгрузки — из data/raw/meta.csv. Шаблон и CSS не меняются
(скилл html-report), повторяющиеся блоки KPI/баров/таблиц
размножаются под вопросы В1–В5 из PLAN.md. Заполненные пользователем
личные данные (filled_meter_readings.json) сюда не читаются.
"""

import csv
import html
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROCESSED_DIR = ROOT / "data" / "processed"
RAW_DIR = ROOT / "data" / "raw"
TEMPLATE_PATH = ROOT / ".opencode/skills/html-report/template.html"
OUTPUT_PATH = ROOT / "reports" / "report.html"

LIMITATIONS = (
    "Только 2 поставщика и один снимок на дату выгрузки: обобщений на все ЖКУ нет. "
    "«Мой МРЦ» в расчёты не входит (при запросе отдаёт 403). У astrg.ru "
    "самоподписанный сертификат: fetch.py не проверяет TLS только для этого хоста. "
    "Каналы задекларированы на страницах и не проверялись отправкой форм — "
    "персональные данные поставщикам не передавались. Срок на самих страницах "
    "передачи показаний не указан (В4); срок «до 20 числа каждого месяца» в выводе — "
    "ответ пользователя от 19.12.2026, сайтами не подтверждён: Газпром в новости "
    "от 08.10.2026 указывает передачу показаний до 25 числа."
)


def read_csv(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def bar_rows(items: list[tuple[str, int]]) -> str:
    maximum = max((value for _, value in items), default=0) or 1
    rows = []
    for label, value in items:
        percent = round(value * 100 / maximum)
        rows.append(
            '    <div class="bar-row">\n'
            f"      <div>{esc(label)}</div>\n"
            f'      <div class="bar-track"><div class="bar-fill" style="width:{percent}%"></div></div>\n'
            f'      <div class="bar-value">{value}</div>\n'
            "    </div>"
        )
    return "\n".join(rows)


def render_report(processed_dir: Path, raw_dir: Path, template_path: Path) -> str:
    summary = read_csv(processed_dir / "table1_summary.csv")
    fields = read_csv(processed_dir / "table2_fields.csv")
    categories = read_csv(processed_dir / "table3_categories.csv")
    metrics = read_csv(processed_dir / "overlap_metrics.csv")[0]
    meta = read_csv(raw_dir / "meta.csv")

    by_slug = {row["slug"]: row for row in summary}
    slugs = [row["slug"] for row in summary]
    first, second = summary[0], summary[1]
    deadline_total = sum(int(row["deadline_found"]) for row in summary)
    max_channels_row = max(summary, key=lambda r: int(r["channels_count"]))

    kpis = [
        ("Обязательных полей *", f"{first['mandatory_fields_count']} / {second['mandatory_fields_count']}",
         "", "В2, оба поставщика"),
        ("Каналов передачи (макс.)", max_channels_row["channels_count"], "up",
         max_channels_row["channels"]),
        ("Индекс Жаккара полей", metrics["jaccard"],
         "down" if float(metrics["jaccard"]) < 0.5 else "up",
         f"пересечение {metrics['intersection']} из {metrics['union']}"),
        ("Срок указан на странице", f"{deadline_total} из {len(summary)}", "", "В4 по снимкам страниц"),
    ]
    kpi_html = "\n".join(
        f'    <div class="kpi"><span>{esc(label)}</span><b>{esc(value)}</b>'
        f'<i class="{cls}">{esc(note)}</i></div>'
        for label, value, cls, note in kpis
    )

    def table_row(cells: list[str], numeric_from: int = 1) -> str:
        tds = []
        for idx, cell in enumerate(cells):
            cls = ' class="num"' if idx >= numeric_from else ""
            tds.append(f"<td{cls}>{esc(cell)}</td>")
        return "      <tr>" + "".join(tds) + "</tr>"

    summary_note = lambda r: (  # noqa: E731
        f"каналов: {r['channels_count']} ({r['channels']}); "
        f"срок на странице: {r['deadline_found']}"
        + (f" — «{r['deadline_quote']}»" if r["deadline_quote"] else "")
        + f"; доп. требований: {r['extra_requirements_count']} ({r['extra_requirements']})"
    )
    main_table_rows = "\n".join(
        table_row([row["supplier"], row["mandatory_fields_count"], summary_note(row)])
        for row in summary
    )
    fields_table_rows = "\n".join(
        table_row([f["supplier"], f["label"], f["category"], f["input_names"]], numeric_from=99)
        for f in fields
    )
    category_headers = [by_slug[slug]["supplier"] if slug in by_slug else slug for slug in slugs]
    categories_table_rows = "\n".join(
        table_row([row["category"], *[row[slug] for slug in slugs]])
        for row in categories
    )

    successful_meta = [m for m in meta if str(m.get("http_code", "")).startswith("2")]
    fetch_dates = sorted({m["fetch_date"] for m in successful_meta})
    sources_text = "; ".join(
        f'{m["url"]} (выгрузка {m["fetch_date"]})' for m in successful_meta
    )
    period_text = (
        f"снимок {fetch_dates[0]}" if len(fetch_dates) == 1
        else f"снимки {fetch_dates[0]} — {fetch_dates[-1]}"
    )

    conclusion = (
        f"У {first['supplier']} обязательных полей* — {first['mandatory_fields_count']}, "
        f"у {second['supplier']} — {second['mandatory_fields_count']}; совпадает только "
        f"{metrics['intersection']} из {metrics['union']} категорий (Жаккар {metrics['jaccard']}). "
        f"Каналов передачи: {first['channels_count']} ({first['channels']}) против "
        f"{second['channels_count']} ({second['channels']}). Срок на страницах указан у "
        f"{deadline_total} из {len(summary)} поставщиков; в выводе принят срок приёма "
        f"до 20 числа каждого месяца по ответу пользователя (см. «Ограничения»)."
    )

    extra_sections = f"""
  <h2>Каналы передачи показаний (В1)</h2>
  <div class="bars">
{bar_rows([(r["supplier"], int(r["channels_count"])) for r in summary])}
  </div>

  <h2>Обязательные поля (В2)</h2>
  <table>
    <thead><tr><th>Поставщик</th><th>Поле*</th><th>Категория</th><th>Поле формы (name)</th></tr></thead>
    <tbody>
{fields_table_rows}
    </tbody>
  </table>

  <h2>Совпадение категорий полей (В3)</h2>
  <table>
    <thead><tr><th>Категория</th>{"".join(f'<th class="num">{esc(h)}</th>' for h in category_headers)}</tr></thead>
    <tbody>
{categories_table_rows}
    </tbody>
  </table>
  <p>Пересечение: {esc(metrics['intersection'])} ({esc(metrics['common_categories'])}); объединение: {esc(metrics['union'])}; индекс Жаккара: {esc(metrics['jaccard'])}.</p>
"""

    text = template_path.read_text(encoding="utf-8")
    lines = text.splitlines()

    def replace_lines_containing(marker: str, replacement: list[str]) -> None:
        nonlocal lines
        for idx, line in enumerate(lines):
            if marker in line:
                lines[idx:idx + 1] = replacement
                return
        raise ValueError(f"Не найден блок {marker!r} в шаблоне")

    replace_lines_containing("{{МЕТРИКА}}", kpi_html.splitlines())
    replace_lines_containing("{{row_name}}", main_table_rows.splitlines())

    # Служебный комментарий шаблона над барами содержит {{bar_percent}} — не часть отчёта
    lines = [line for line in lines if "{{bar_percent}}" not in line or "<!--" not in line]

    # Блок .bar-row занимает строки от открытия до строки с {{bar_value}} включительно и закрывающего </div>
    start = next(i for i, line in enumerate(lines) if '<div class="bar-row">' in line)
    end = next(i for i, line in enumerate(lines) if "{{bar_value}}" in line) + 1
    mandatory_bars = bar_rows(
        [(r["supplier"], int(r["mandatory_fields_count"])) for r in summary]
    )
    lines[start:end + 1] = mandatory_bars.splitlines()

    text = "\n".join(lines)
    replacements = {
        "{{title}}": "Передача показаний ЖКУ: каналы, обязательные поля и сроки",
        "{{subtitle}}": (
            f"Поставщики: {first['supplier']}; {second['supplier']}. "
            f"Период снимка: {', '.join(fetch_dates)}. Вопросы В1–В5 из PLAN.md."
        ),
        "{{conclusion}}": conclusion,
        "{{bar_title}}": "Обязательные поля со звёздочкой (В2)",
        "{{table_title}}": "Сводка по вопросам плана",
        "{{col_name}}": "Поставщик",
        "{{col_value}}": "Обязательных полей*",
        "{{col_note}}": "Каналы; срок; доп. требования",
        "{{source}}": sources_text,
        "{{script}}": (
            "scripts/fetch.py → scripts/analyze.py → scripts/build_report.py "
            "(числа — только из data/processed/*.csv)"
        ),
        "{{period}}": period_text,
        "{{limitations}}": LIMITATIONS,
        "{{date}}": ", ".join(fetch_dates),
    }
    for placeholder, value in replacements.items():
        text = text.replace(placeholder, esc(value))

    text = text.replace("\n  <h2>Как считали</h2>", extra_sections + "\n  <h2>Как считали</h2>", 1)
    if "{{" in text:
        leftovers = sorted(set(re.findall(r"\{\{[^}]+\}\}", text)))
        raise ValueError(f"В шаблоне остались плейсхолдеры: {leftovers}")
    return text


def main() -> int:
    report = render_report(PROCESSED_DIR, RAW_DIR, TEMPLATE_PATH)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(report, encoding="utf-8")
    print(f"Отчёт записан: {OUTPUT_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
