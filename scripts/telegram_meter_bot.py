#!/usr/bin/env python3
"""Telegram-бот передачи показаний газа и воды поставщикам.

Отдельный бот (не бот уведомлений OpenCode): токен и chat_id лежат
вне git — ~/.config/telegram-meter-bot/env
(TELEGRAM_BOT_TOKEN=..., TELEGRAM_CHAT_ID=...).

Формат сообщений в Telegram (две переменные — «газ» и «вода»):
  /gas 123                  показания газа (целое число кубов)
  газ 123                   то же без слэша
  /water 12.5               вода, один счётчик
  /water 12.5 7.25          вода одним сообщением: холодная и горячая
  вода ...                  то же без слэша
  ДА / НЕТ                  подтвердить / отменить черновик

Напоминание «Необходимо передать показания ЖКУ!» бот сам шлёт
15-го числа в 09:00 (REMINDER_DAY / REMINDER_TIME в конфиге);
дата последней отправки — reminder_state.txt рядом с конфигом,
повторов в тот же день нет.

Остальные обязательные поля (лицевой счёт, телефон, серийный номер,
e-mail) берутся из заполненного локально профиля
data/processed/filled_meter_readings.json и в чат/лог полными не
попадают (маскируются). Отправка — сразу после подтверждения:
вода — POST формы Астрводоканала, газ — POST формы Contact Form 7
на astrg.ru.

Режимы:
  python3 scripts/telegram_meter_bot.py --discover
      Печатает chat_id первого написавшего /start — его нужно
      вписать TELEGRAM_CHAT_ID в конфиг.
  python3 scripts/telegram_meter_bot.py
      Основной поллинг.
"""

import argparse
import csv
import html as html_lib
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from http.cookiejar import CookieJar
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = Path.home() / ".config" / "telegram-meter-bot" / "env"
DEFAULT_PROFILE = ROOT / "data" / "processed" / "filled_meter_readings.json"
LOG_PATH = ROOT / "data" / "processed" / "telegram_submissions.log.jsonl"
WATER_URL = "https://astrvodokanal.ru/abonentam/peredacha-pokazaniy-priborov-ucheta/index.php"
GAS_PAGE_URL = "https://www.astrg.ru/?page_id=14208"
GAS_FEEDBACK_URL = "https://www.astrg.ru/wp-json/contact-form-7/v1/contact-forms/{form_id}/feedback"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
_API = "https://api.telegram.org/bot{token}/{method}"
_PLACEHOLDERS = {"", "...", "<token>", "YOUR_TOKEN_HERE"}


class BotConfigError(Exception):
    pass


class SubmitError(Exception):
    pass


# --- конфиг и профиль -------------------------------------------------------

REMINDER_TEXT = "Необходимо передать показания ЖКУ!"
REMINDER_HTML = f"<b>{REMINDER_TEXT}</b>"
DEFAULT_REMINDER_DAY = 15
DEFAULT_REMINDER_TIME = "09:00"


def load_config(path: Path) -> tuple[str, str | None, int, str]:
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        raise BotConfigError(f"не найден файл конфигурации: {path}") from None
    values = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip("\"'")
    token = values.get("TELEGRAM_BOT_TOKEN", "")
    if token in _PLACEHOLDERS:
        raise BotConfigError(f"не задан TELEGRAM_BOT_TOKEN в {path}")
    try:
        reminder_day = int(values.get("REMINDER_DAY") or DEFAULT_REMINDER_DAY)
        if not 1 <= reminder_day <= 28:
            raise ValueError
        reminder_time = values.get("REMINDER_TIME") or DEFAULT_REMINDER_TIME
        hours, minutes = (int(part) for part in reminder_time.split(":"))
        if not (0 <= hours <= 23 and 0 <= minutes <= 59):
            raise ValueError
    except ValueError:
        raise BotConfigError("REMINDER_DAY должен быть 1–28, REMINDER_TIME — ЧЧ:ММ") from None
    return token, values.get("TELEGRAM_CHAT_ID") or None, reminder_day, f"{hours:02d}:{minutes:02d}"


def reminder_due(now, last_sent, day: int = DEFAULT_REMINDER_DAY, at_time: str = DEFAULT_REMINDER_TIME) -> bool:
    hours, minutes = (int(part) for part in at_time.split(":"))
    return (
        now.day == day
        and (now.hour, now.minute) >= (hours, minutes)
        and last_sent != now.date()
    )


def check_reminder(now, state_path: Path, send, day: int = DEFAULT_REMINDER_DAY,
                   at_time: str = DEFAULT_REMINDER_TIME) -> bool:
    """Отправляет напоминание один раз в месяц; дата отправки — в state_path."""
    try:
        last_sent = date.fromisoformat(Path(state_path).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        last_sent = None
    if not reminder_due(now, last_sent, day, at_time):
        return False
    send(REMINDER_HTML)
    Path(state_path).parent.mkdir(parents=True, exist_ok=True)
    Path(state_path).write_text(now.date().isoformat(), encoding="utf-8")
    return True


def load_profile(path: Path = DEFAULT_PROFILE) -> dict:
    """Раскладывает заполненные локально поля по поставщикам (без печати значений)."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise BotConfigError(f"нет заполненного профиля: {path}") from None

    def find(supplier: str, *needles: str) -> str:
        for key, value in raw.items():
            if supplier in key and all(n.lower() in key.lower() for n in needles):
                return str(value).strip()
        return ""

    water = {
        "account": find("Астрводоканал", "Лицевой счет"),
        "phone": find("Астрводоканал", "телефон"),
        "serial": find("Астрводоканал", "Серийный номер"),
    }
    gas = {
        "account": find("Газпром", "Номер лицевого счета"),
        "email": find("Газпром", "Адрес электронной почты"),
        "phone": water["phone"],
    }
    missing = [f"вода.{k}" for k, v in water.items() if not v]
    missing += [f"газ.{k}" for k, v in gas.items() if not v]
    if missing:
        raise BotConfigError("В профиле не заполнены поля: " + ", ".join(missing))
    return {"water": water, "gas": gas}


def mask(value: str, keep: int = 4) -> str:
    value = str(value)
    return "***" + value[-keep:] if len(value) > keep else "***"


def mask_email(value: str) -> str:
    local, sep, domain = str(value).partition("@")
    return (local[:1] + "***@" + domain) if sep else "***"


# --- отправка поставщикам ---------------------------------------------------

def _request(url: str, data: bytes | None = None):
    headers = {"User-Agent": USER_AGENT}
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    return urllib.request.Request(url, data=data, headers=headers)


def _read_text(response) -> str:
    return response.read().decode("utf-8", errors="ignore")


def _visible_text(html_text: str) -> str:
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html_text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html_lib.unescape(text)).strip()


def _snippet(text: str, profile_values: list[str], limit: int = 200) -> str:
    snippet = _visible_text(text)[:limit]
    for value in profile_values:
        if value:
            snippet = snippet.replace(value, "***")
    return snippet


def production_opener(verify_tls: bool = True):
    jar = CookieJar()
    handlers = [urllib.request.HTTPCookieProcessor(jar)]
    if not verify_tls:
        handlers.append(
            urllib.request.HTTPSHandler(context=ssl._create_unverified_context())
        )
    opener = urllib.request.build_opener(*handlers)

    def open_url(request, timeout=None):
        return opener.open(request, timeout=timeout or 30)

    return open_url


def submit_water(profile: dict, readings: dict, opener) -> str:
    with opener(_request(WATER_URL), timeout=30) as resp:  # GET: cookies сессии
        _read_text(resp)
    fields = [
        ("account_number", profile["account"]),
        ("phone", profile["phone"]),
    ]
    if "cold" in readings:
        fields.append(("serialCold[]", readings.get("serial_cold", profile["serial"])))
        fields.append(("meterCold[]", readings["cold"]))
    if "hot" in readings:
        fields.append(("serialHot[]", readings.get("serial_hot", profile["serial"])))
        fields.append(("meterHot[]", readings["hot"]))
    fields += [("check[]", "1"), ("submit", "Отправить показания")]
    data = urllib.parse.urlencode(fields, doseq=True).encode()
    with opener(_request(WATER_URL, data), timeout=30) as resp:
        body = _read_text(resp)
        status = getattr(resp, "status", 200)
    visible = _visible_text(body).lower()
    if status != 200 or any(m in visible for m in ("произошла ошибка", "не удалось отправить")):
        raise SubmitError(
            f"вода: HTTP {status}: " + _snippet(body, list(profile.values()))
        )
    return "OK вода: форма принята"


def submit_gas(profile: dict, readings: dict, opener, today: str | None = None) -> str:
    with opener(_request(GAS_PAGE_URL), timeout=30) as resp:
        page = _read_text(resp)
    hidden = {}
    for tag in re.finditer(r"<input\b[^>]*type=[\"']hidden[\"'][^>]*>", page, flags=re.I):
        name = re.search(r'name=["\']([^"\']+)["\']', tag.group(0))
        value = re.search(r'value=["\']([^"\']*)["\']', tag.group(0))
        if name:
            hidden[name.group(1)] = html_lib.unescape(value.group(1)) if value else ""
    form_id = hidden.get("_wpcf7", "14220")
    fields = list(hidden.items()) + [
        ("date-226", today or date.today().isoformat()),
        ("lic_number", profile["account"]),
        ("pokaz_pribor", readings["reading"]),
        ("email-685", profile["email"]),
        ("phone", profile.get("phone", "")),
        ("textarea-604", ""),
        ("text-honey", ""),
        ("checkbox-825", "1"),
    ]
    data = urllib.parse.urlencode(fields, doseq=True).encode()
    url = GAS_FEEDBACK_URL.format(form_id=form_id)
    with opener(_request(url, data), timeout=30) as resp:
        body = _read_text(resp)
        status = getattr(resp, "status", 200)
    if "mail_sent" in body or "wpcf7-mail-sent-ok" in body:
        return "OK газ: форма принята"
    raise SubmitError(
        f"газ: HTTP {status}: " + _snippet(body, list(profile.values()))
    )


# --- логика диалога ---------------------------------------------------------

HELP_TEXT = (
    "Бот передачи показаний. Две переменные:\n"
    "газ <число> — целое число кубов, например: газ 123 (или /gas 123)\n"
    "вода <число> — один счётчик, например: вода 12.5 (или /water 12.5)\n"
    "вода <холод> <горяч> — два счётчика одним сообщением: вода 12.5 7.25\n"
    "После команды бот покажет черновик; отправка — только после вашего «ДА»."
)


def _norm_number(raw: str) -> str | None:
    raw = raw.strip().replace(",", ".")
    return raw if re.fullmatch(r"\d+(\.\d{1,3})?", raw) else None


class MeterBot:
    def __init__(self, owner_chat_id, profile, send, submit_water, submit_gas, log=None):
        self.owner_chat_id = str(owner_chat_id)
        self.profile = profile
        self.send = send
        self.submit_water_fn = submit_water
        self.submit_gas_fn = submit_gas
        self.log = log or (lambda *args: None)
        self.draft: dict | None = None

    def handle_text(self, chat_id, text: str) -> str:
        if str(chat_id) != self.owner_chat_id:
            return ""
        reply = self._handle(text.strip())
        if reply:
            self.send(reply)
        return reply

    def _handle(self, text: str) -> str:
        low = text.lower()
        if low in ("да", "yes", "/confirm", "подтверждаю"):
            return self._confirm()
        if low in ("нет", "no", "/cancel", "отмена"):
            self.draft = None
            return "Отменено, ничего не отправлено."
        command = re.sub(r"(@\w+)$", "", low.split()[0]) if low.split() else ""
        args = text.split()[1:] if len(text.split()) > 1 else []
        try:
            if command in ("/start", "/help"):
                return HELP_TEXT
            if command in ("/gas", "газ", "gas"):
                return self._draft_gas(args)
            if command in ("/water", "вода", "water"):
                return self._draft_water_both(args)
        except ValueError as exc:
            return str(exc)
        return "Не понял команду.\n" + HELP_TEXT

    def _draft_gas(self, args: list[str]) -> str:
        if len(args) != 1 or not re.fullmatch(r"\d{1,9}", args[0]):
            raise ValueError("Газ: нужно одно целое число кубов, например /gas 123")
        self.draft = {"supplier": "gas", "readings": {"reading": args[0]}}
        gas = self.profile["gas"]
        return (
            f"Черновик (газ): показание {args[0]}, лицевой счёт {mask(gas['account'])}, "
            f"e-mail {mask_email(gas['email'])}.\nОтправить поставщику? Напишите ДА или НЕТ."
        )

    def _draft_water_both(self, args: list[str]) -> str:
        if len(args) == 1 and _norm_number(args[0]) is not None:
            readings = {"cold": _norm_number(args[0])}
            self.draft = {"supplier": "water", "readings": readings}
            return self._water_summary(readings)
        if len(args) != 2 or _norm_number(args[0]) is None or _norm_number(args[1]) is None:
            raise ValueError("Вода: одно число (один счётчик) или два — холодная и горячая, например вода 12.5 или вода 12.5 7.25")
        readings = {"cold": _norm_number(args[0]), "hot": _norm_number(args[1])}
        self.draft = {"supplier": "water", "readings": readings}
        return self._water_summary(readings)

    def _water_summary(self, readings: dict) -> str:
        water = self.profile["water"]
        lines = [f"Черновик (вода): лицевой счёт {mask(water['account'])}, телефон {mask(water['phone'])}."]
        serial_note = ""
        if "cold" in readings:
            serial = readings.get("serial_cold", water["serial"])
            lines.append(f"Холодная: {readings['cold']} (серийный {mask(serial, 3)})")
        if "hot" in readings:
            serial = readings.get("serial_hot", water["serial"])
            lines.append(f"Горячая: {readings['hot']} (серийный {mask(serial, 3)})")
            if "cold" in readings and "serial_hot" not in readings:
                serial_note = "\nВнимание: серийный номер в профиле один и используется для обоих счётчиков; если у горячей воды другой номер — обновите профиль перед подтверждением."
        lines.append("Отправить поставщику? Напишите ДА или НЕТ." + serial_note)
        return "\n".join(lines)

    def _confirm(self) -> str:
        if not self.draft:
            return "Нет черновика. Сначала пришлите /gas или /water."
        draft, self.draft = self.draft, None
        supplier = draft["supplier"]
        account = self.profile[supplier]["account"]
        try:
            if supplier == "gas":
                result = self.submit_gas_fn(draft["readings"])
            else:
                result = self.submit_water_fn(draft["readings"])
        except Exception as exc:  # поставщик недоступен / форма отклонила
            self.log(supplier, draft["readings"], mask(account), f"Ошибка: {exc}")
            return f"Не удалось отправить поставщику: {exc}\nЧерновик сброшен, ничего повторно не отправлено."
        self.log(supplier, draft["readings"], mask(account), result)
        return f"{result}. Черновик отправлен."


def append_log(supplier: str, readings: dict, masked_account: str, result: str) -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "supplier": supplier,
        "readings": readings,
        "account": masked_account,
        "result": result[:300],
    }
    with open(LOG_PATH, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


# --- Telegram API и поллинг -------------------------------------------------

def api_call(token: str, method: str, params: dict) -> dict:
    data = urllib.parse.urlencode(params).encode()
    request = urllib.request.Request(
        _API.format(token=token, method=method), data=data, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=40) as response:
            payload = json.loads(response.read().decode())
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise BotConfigError(f"Telegram API недоступен ({type(exc).__name__})") from None
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        description = str((payload or {}).get("description") or "неизвестная ошибка")
        raise BotConfigError(description.replace(token, "***"))
    return payload


def load_offset(path: Path) -> int:
    try:
        return int(Path(path).read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        return 0


def save_offset(path: Path, offset: int) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(str(offset), encoding="utf-8")


def discover(token: str) -> int:
    print("Жду /start от владельца в новом боте (Ctrl+C — выход)...", flush=True)
    offset = 0
    allowed = json.dumps(["message"])
    try:
        while True:
            payload = api_call(token, "getUpdates", {"offset": offset, "timeout": 25, "allowed_updates": allowed})
            for update in payload.get("result") or []:
                offset = update["update_id"] + 1
                message = update.get("message") or {}
                chat = message.get("chat") or {}
                if chat.get("type") == "private" and "id" in chat:
                    print(f"DISCOVER chat_id={chat['id']}", flush=True)
                    api_call(token, "sendMessage", {
                        "chat_id": chat["id"],
                        "text": "Бот показаний: chat_id получен. Владелец впишет его в конфиг, после чего бот начнёт принимать /gas и /water.",
                    })
    except KeyboardInterrupt:
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Telegram-бот передачи показаний")
    parser.add_argument("--discover", action="store_true", help="узнать chat_id владельца")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--profile", default=str(DEFAULT_PROFILE))
    args = parser.parse_args(argv)

    config_path = Path(os.path.expanduser(args.config))
    try:
        token, chat_id, reminder_day, reminder_time = load_config(config_path)
        if args.discover:
            return discover(token)
        if not chat_id:
            print("Не задан TELEGRAM_CHAT_ID. Узнайте его: python3 scripts/telegram_meter_bot.py --discover", file=sys.stderr)
            return 2
        profile = load_profile(Path(args.profile))
    except BotConfigError as exc:
        print(f"Ошибка конфигурации: {exc}", file=sys.stderr)
        return 2

    water_opener = production_opener(verify_tls=True)
    gas_opener = production_opener(verify_tls=False)
    bot = MeterBot(
        owner_chat_id=chat_id,
        profile=profile,
        send=lambda text: api_call(token, "sendMessage", {"chat_id": chat_id, "text": text}),
        submit_water=lambda readings: submit_water(profile["water"], readings, water_opener),
        submit_gas=lambda readings: submit_gas(profile["gas"], readings, gas_opener),
        log=append_log,
    )
    offset_path = config_path.parent / "offset.txt"
    offset = load_offset(offset_path)
    allowed = json.dumps(["message"])
    reminder_state_path = config_path.parent / "reminder_state.txt"

    def maybe_remind() -> None:
        try:
            if check_reminder(
                datetime.now().astimezone(), reminder_state_path,
                lambda text: api_call(token, "sendMessage", {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}),
                reminder_day, reminder_time,
            ):
                print(f"Напоминание отправлено ({REMINDER_TEXT})", flush=True)
        except Exception as exc:
            print(f"Напоминание не отправлено: {exc}", flush=True)

    print("Бот показаний запущен (Ctrl+C — выход).", flush=True)
    maybe_remind()
    try:
        while True:
            try:
                payload = api_call(token, "getUpdates", {"offset": offset, "timeout": 25, "allowed_updates": allowed})
            except BotConfigError as exc:
                print(f"Telegram API: {exc}; повтор через 5 с", flush=True)
                time.sleep(5)
                continue
            for update in payload.get("result") or []:
                offset = update["update_id"] + 1
                save_offset(offset_path, offset)
                message = update.get("message") or {}
                chat = message.get("chat") or {}
                text = message.get("text") or ""
                if text:
                    bot.handle_text(str(chat.get("id", "")), text)
            maybe_remind()
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
