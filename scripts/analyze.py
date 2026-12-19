#!/usr/bin/env python3
"""Считает ответы на вопросы В1–В5 из PLAN.md по снимкам в data/raw/.

Запуск из корня репозитория:  python3 scripts/analyze.py
Вход:  свежий (по дате в имени) data/raw/<slug>_YYYY-MM-DD.html
Выход: data/processed/table1_summary.csv, table2_fields.csv,
       table3_categories.csv, overlap_metrics.csv.

Правила подсчёта — PLAN.md §2. Основной блок страницы: от последнего
заголовка «Передача показаний…» до подвальных маркеров; шапка и меню
в основной блок не входят (телефоны шапки считаем отдельно, В1).
Только стандартная библиотека Python.
"""

import csv
import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
PROCESSED_DIR = ROOT / "data" / "processed"

SUPPLIERS = [
    ("astrovodokanal", "МУП г. Астрахани «Астрводоканал»"),
    ("astrg", "ООО «Газпром межрегионгаз Астрахань»"),
]

CATEGORY_ORDER = [
    "лицевой счёт",
    "телефон",
    "серийный номер счётчика",
    "показание счётчика",
    "дата снятия показаний",
    "e-mail",
]

# Подстроки HTML-имён полей (name) по категориям — для таблицы 2.
NAME_HINTS = {
    "лицевой счёт": ("account", "lic"),
    "телефон": ("phone", "tel"),
    "серийный номер счётчика": ("serial",),
    "показание счётчика": ("meter", "pokaz"),
    "дата снятия показаний": ("date",),
    "e-mail": ("email", "mail"),
}

FOOTER_MARKERS = [
    "Полезные ссылки",
    "* - Поля, обязательные",
    "Поделитесь электронным адресом",
]

DEADLINE_PATTERNS = [
    r"до\s+\d{1,2}(?:-го|-й|его)?\s*(?:числа|числом)",
    r"\d{1,2}(?:-го|-й)?\s+числа",
    r"(?:срок|крайний срок)[^.]{0,60}показан",
    r"показан[^.]{0,60}(?:срок|числа)",
    r"прин\w+\s+показан[^.]{0,60}до\s+\d",
]

PHONE_RE = re.compile(
    r"(?:\+\d[\d\s()\-]{9,}\d"
    r"|\(\d{3,4}\)\s*\d{2,3}\s*[- ]\s*\d{2}\s*[- ]\s*\d{2}"
    r"|\(\d{3,4}\)\s*\d{3}\s*-\s*\d{3}"
    r"|8[\s\-]*800[\s\-]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2})"
)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


class PageParser(HTMLParser):
    """Видимый текст страницы и имена полей форм (input/textarea/select)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.text_parts: list[str] = []
        self.input_names: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip_depth += 1
        elif tag in ("input", "textarea", "select"):
            name = dict(attrs).get("name")
            if name:
                self.input_names.append(name)

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip_depth:
            self.skip_depth -= 1

    def handle_data(self, data):
        if not self.skip_depth and data.strip():
            self.text_parts.append(data.strip())


def visible_text(html: str) -> tuple[str, list[str]]:
    parser = PageParser()
    parser.feed(html)
    text = re.sub(r"\s+", " ", " ".join(parser.text_parts)).strip()
    return text, parser.input_names


def main_block(text: str) -> str:
    """Основной блок: от последнего заголовка про показания до подвала."""
    headings = list(re.finditer(r"Передат\w*\s+показан\w*", text, flags=re.I))
    block = text[headings[-1].start():] if headings else text
    cut = len(block)
    for marker in FOOTER_MARKERS:
        idx = block.find(marker)
        if idx > 0:
            cut = min(cut, idx)
    return block[:cut].strip()


def mandatory_labels(block: str) -> list[str]:
    """Подписи полей со звёздочкой: «*Лицевой счёт:» или «Дата *:».

    Режем блок по двоеточиям; подпись — хвост после последнего
    знака конца предложения. Повторы без звёздочки не попадают.
    """
    labels = []
    for chunk in block.split(":"):
        tail = re.split(r"[.!?]\s+", chunk)[-1]
        if "*" not in tail:
            continue
        # Префиксная звёздочка («*Лицевой счёт:»): подпись начинается со
        # звёздочки, всё перед ней — посторонний текст соседних блоков.
        star = tail.find("*")
        if star > 0 and star + 1 < len(tail) and tail[star + 1].isalpha():
            tail = tail[star:]
        label = re.sub(r"\s+", " ", tail).strip().strip("* ").strip()
        if len(label) < 3 or label.startswith("- Поля"):
            continue
        labels.append(label)
    return labels


def categorize(label: str) -> str:
    low = label.lower()
    rules = [
        ("лицев", "лицевой счёт"),
        ("дата", "дата снятия показаний"),
        ("серийн", "серийный номер счётчика"),
        ("телефон", "телефон"),
        ("почт", "e-mail"),
        ("e-mail", "e-mail"),
        ("email", "e-mail"),
        ("показан", "показание счётчика"),
    ]
    for needle, category in rules:
        if needle in low:
            return category
    return f"прочее: {label}"


def input_names_for(category: str, input_names: list[str]) -> str:
    hints = NAME_HINTS.get(category, ())
    matched = [n for n in input_names if any(h in n.lower() for h in hints)]
    return ";".join(sorted(set(matched)))


def find_channels(block: str) -> list[str]:
    low = block.lower()
    channels = []
    if re.search(r"форму ниже|форма ниже|через форму|ввести показания", low):
        channels.append("веб-форма")
    if EMAIL_RE.search(block):
        channels.append("e-mail")
    if re.search(r"передат\w*[^.]{0,80}по телефону|по телефону[^.]{0,80}показан", low):
        channels.append("телефон")
    return channels


def reference_phones_count(text: str) -> int:
    phones = {re.sub(r"\D", "", m.group(0)) for m in PHONE_RE.finditer(text)}
    return len({p for p in phones if len(p) >= 10})


def deadline(block: str) -> tuple[int, str]:
    for pattern in DEADLINE_PATTERNS:
        match = re.search(pattern, block, flags=re.I)
        if match:
            start = max(0, match.start() - 60)
            quote = re.sub(r"\s+", " ", block[start:match.end() + 60]).strip()
            return 1, quote
    return 0, ""


def extra_requirements(block: str) -> list[str]:
    low = block.lower()
    found = []
    if re.search(r"без учета дробной|без дробной|целых кубах|в целых(?!\s+числах)", low):
        found.append("формат показаний")
    if "соглас" in low and "персональн" in low:
        found.append("согласие на обработку ПДн")
    if "оставьте это поле пустым" in low:
        found.append("антибот-поле")
    return found


def analyze_page(html: str) -> dict:
    text, input_names = visible_text(html)
    block = main_block(text)
    fields = []
    for label in mandatory_labels(block):
        category = categorize(label)
        fields.append(
            {
                "label": label,
                "category": category,
                "input_names": input_names_for(category, input_names),
            }
        )
    channels = find_channels(block)
    extras = extra_requirements(block)
    found, quote = deadline(block)
    return {
        "channels": channels,
        "channels_count": len(channels),
        "reference_phones_count": reference_phones_count(text),
        "fields": fields,
        "mandatory_count": len(fields),
        "categories": [f["category"] for f in fields],
        "deadline_found": found,
        "deadline_quote": quote,
        "extra_requirements": extras,
        "extra_count": len(extras),
    }


def overlap(categories_a: list[str], categories_b: list[str]) -> dict:
    set_a, set_b = set(categories_a), set(categories_b)
    intersection = len(set_a & set_b)
    union = len(set_a | set_b)
    return {
        "intersection": intersection,
        "union": union,
        "jaccard": intersection / union if union else 0.0,
        "common": sorted(set_a & set_b),
        "union_categories": sorted(set_a | set_b),
    }


def latest_snapshot(slug: str) -> Path:
    candidates = sorted(RAW_DIR.glob(f"{slug}_*.html"))
    if not candidates:
        raise FileNotFoundError(
            f"Нет снимка {slug} в data/raw/ — сначала запустите: python3 scripts/fetch.py"
        )
    return candidates[-1]


def write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    summary_rows, field_rows, results = [], [], {}
    for slug, name in SUPPLIERS:
        path = latest_snapshot(slug)
        result = analyze_page(path.read_text(encoding="utf-8", errors="ignore"))
        results[slug] = result
        summary_rows.append(
            {
                "supplier": name,
                "slug": slug,
                "snapshot_file": path.name,
                "channels_count": result["channels_count"],
                "channels": "; ".join(result["channels"]),
                "reference_phones_count": result["reference_phones_count"],
                "mandatory_fields_count": result["mandatory_count"],
                "deadline_found": result["deadline_found"],
                "deadline_quote": result["deadline_quote"],
                "extra_requirements_count": result["extra_count"],
                "extra_requirements": "; ".join(result["extra_requirements"]),
            }
        )
        for field in result["fields"]:
            field_rows.append({"supplier": name, "slug": slug, **field})

    slugs = [slug for slug, _ in SUPPLIERS]
    metrics = overlap(results[slugs[0]]["categories"], results[slugs[1]]["categories"])

    categories = list(CATEGORY_ORDER)
    for result in results.values():
        for category in result["categories"]:
            if category not in categories:
                categories.append(category)
    category_rows = []
    for category in categories:
        row = {"category": category}
        for slug in slugs:
            row[slug] = 1 if category in results[slug]["categories"] else 0
        category_rows.append(row)

    write_csv(
        PROCESSED_DIR / "table1_summary.csv",
        [
            "supplier", "slug", "snapshot_file", "channels_count", "channels",
            "reference_phones_count", "mandatory_fields_count", "deadline_found",
            "deadline_quote", "extra_requirements_count", "extra_requirements",
        ],
        summary_rows,
    )
    write_csv(
        PROCESSED_DIR / "table2_fields.csv",
        ["supplier", "slug", "label", "category", "input_names"],
        field_rows,
    )
    write_csv(
        PROCESSED_DIR / "table3_categories.csv",
        ["category", *slugs],
        category_rows,
    )
    write_csv(
        PROCESSED_DIR / "overlap_metrics.csv",
        ["intersection", "union", "jaccard", "common_categories", "union_categories"],
        [
            {
                "intersection": metrics["intersection"],
                "union": metrics["union"],
                "jaccard": f"{metrics['jaccard']:.4f}",
                "common_categories": "; ".join(metrics["common"]),
                "union_categories": "; ".join(metrics["union_categories"]),
            }
        ],
    )

    for row in summary_rows:
        print(
            f"{row['supplier']}: каналов={row['channels_count']} ({row['channels']}), "
            f"справочных телефонов на странице={row['reference_phones_count']}, "
            f"обязательных полей*={row['mandatory_fields_count']}, "
            f"срок указан={row['deadline_found']}, доп. требований={row['extra_requirements_count']} "
            f"({row['extra_requirements']})"
        )
    print(
        f"Совпадение категорий (В3): пересечение={metrics['intersection']}, "
        f"объединение={metrics['union']}, Жаккар={metrics['jaccard']:.4f}"
    )
    print("Таблицы записаны в data/processed/: table1_summary.csv, table2_fields.csv, "
          "table3_categories.csv, overlap_metrics.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
