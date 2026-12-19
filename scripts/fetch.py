#!/usr/bin/env python3
"""Скачивает страницы передачи показаний в data/raw/ (PLAN.md, §5 шаг 1).

Запуск из корня репозитория:  python3 scripts/fetch.py
Файлы: data/raw/<supplier>_YYYY-MM-DD.html (дата выгрузки в имени)
и data/raw/meta.csv (URL, дата, HTTP-код, размер, SHA-256).
Источник «Мой МРЦ» не скачиваем: он отдаёт 403 (PLAN.md §3, §6).
Для astrg.ru сертификат самоподписанный, поэтому TLS не проверяем
только для этого хоста.
"""

import csv
import hashlib
import ssl
import sys
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"

SOURCES = [
    (
        "astrovodokanal",
        "https://astrvodokanal.ru/abonentam/peredacha-pokazaniy-priborov-ucheta/index.php",
        True,  # проверять TLS
    ),
    (
        "astrg",
        "https://www.astrg.ru/?page_id=14208",
        False,  # самоподписанный сертификат, см. PLAN.md §6
    ),
]

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"


def raw_filename(slug: str, fetch_date: str) -> str:
    return f"{slug}_{fetch_date}.html"


def fetch_one(url: str, verify_tls: bool) -> tuple[int, bytes]:
    context = None if verify_tls else ssl._create_unverified_context()
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30, context=context) as response:
        return response.status, response.read()


def main() -> int:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    fetch_date = date.today().isoformat()
    rows = []
    ok = 0
    for slug, url, verify_tls in SOURCES:
        filename = raw_filename(slug, fetch_date)
        row = {
            "supplier": slug,
            "url": url,
            "fetch_date": fetch_date,
            "http_code": "",
            "size_bytes": "",
            "sha256": "",
            "filename": filename,
            "error": "",
        }
        try:
            code, body = fetch_one(url, verify_tls)
        except urllib.error.HTTPError as exc:
            row["http_code"] = exc.code
            row["error"] = f"HTTPError: {exc.reason}"
            print(f"{slug}: ОШИБКА HTTP {exc.code}", file=sys.stderr)
        except Exception as exc:  # сеть, TLS, таймаут — фиксируем и идём дальше
            row["error"] = f"{type(exc).__name__}: {exc}"
            print(f"{slug}: ОШИБКА {exc}", file=sys.stderr)
        else:
            (RAW_DIR / filename).write_bytes(body)
            row["http_code"] = code
            row["size_bytes"] = len(body)
            row["sha256"] = hashlib.sha256(body).hexdigest()
            ok += 1
            print(f"{slug}: HTTP {code}, {len(body)} байт -> data/raw/{filename}")
        rows.append(row)

    with open(RAW_DIR / "meta.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"meta: data/raw/meta.csv ({len(rows)} строк, успешно {ok})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
