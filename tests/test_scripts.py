import csv
import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


VODA_HTML = """
<html><head><title>Передача показаний</title></head><body>
<header>Тел: (8512) 111-11-11</header>
<h1>Передача показаний приборов учета</h1>
<p>Просим передавать данные через форму ниже или на электронный адрес:
f-otdel@example.ru – для физических лиц</p>
<form>
*Лицевой счет (указывать л/с поставщика): <input name="account_number">
*Ваш телефон: <input name="phone">
*Серийный номер счетчика: <input name="serialCold[]">
*Показание счетчика: <input name="meterCold[]">
Добавить счетчик Серийный номер счетчика: Показание счетчика:
Я согласен на обработку моих персональных данных
</form>
Полезные ссылки info@example.ru
</body></html>
"""

GAS_HTML = """
<html><body>
<header>Горячая линия (8512) 555-444 8-800-100-35-62</header>
<h1>Передать показания счетчика</h1>
<p>Вы можете ввести показания прибора учета в форму ниже.
Показания вводите в целых кубах без учета дробной части.
Дата снятия показаний *: <input name="date-226" type="date">
Номер лицевого счета *: <input name="lic_number">
Показания прибора учета *: <input name="pokaz_pribor">
Адрес электронной почты *: <input name="email-685">
Контактный телефон: <input name="phone">
Оставьте это поле пустым. Подтверждаю согласие на обработку
персональных данных по 152-ФЗ.
</p>
* - Поля, обязательные для заполнения. Тел: (8512) 48-21-43 e-mail: mail@astrg.example
</body></html>
"""


class TestAnalyze(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a = load("analyze")

    def test_voda_counts(self):
        r = self.a.analyze_page(VODA_HTML)
        self.assertEqual(r["channels_count"], 2)  # форма + e-mail
        self.assertEqual(r["mandatory_count"], 4)
        self.assertEqual(
            [f["category"] for f in r["fields"]],
            ["лицевой счёт", "телефон", "серийный номер счётчика", "показание счётчика"],
        )
        self.assertEqual(r["fields"][0]["label"], "Лицевой счет (указывать л/с поставщика)")
        self.assertEqual(r["reference_phones_count"], 1)
        self.assertEqual(r["deadline_found"], 0)
        self.assertEqual(r["extra_count"], 1)  # только согласие на ПДн

    def test_gas_counts(self):
        r = self.a.analyze_page(GAS_HTML)
        self.assertEqual(r["channels_count"], 1)  # mail@ в подвале — не канал
        self.assertEqual(r["mandatory_count"], 4)
        self.assertEqual(r["deadline_found"], 0)
        self.assertEqual(r["extra_count"], 3)  # формат + ПДн + антибот
        self.assertEqual(r["reference_phones_count"], 3)  # горячая линия + 8-800 + подвал

    def test_overlap(self):
        voda = self.a.analyze_page(VODA_HTML)
        gas = self.a.analyze_page(GAS_HTML)
        m = self.a.overlap(voda["categories"], gas["categories"])
        self.assertEqual(m["intersection"], 2)  # лицевой счёт, показание
        self.assertEqual(m["union"], 6)
        self.assertAlmostEqual(m["jaccard"], 2 / 6)

    def test_deadline_detected(self):
        html = VODA_HTML.replace("Просим передавать", "Показания передавайте до 25-го числа. Просим передавать")
        self.assertEqual(self.a.analyze_page(html)["deadline_found"], 1)


class TestFetch(unittest.TestCase):
    def test_filename_has_date(self):
        f = load("fetch")
        self.assertEqual(f.raw_filename("astrg", "2026-12-19"), "astrg_2026-12-19.html")


def write_csv(path: Path, headers, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


class TestBuildReport(unittest.TestCase):
    def test_report_uses_only_csv_numbers_and_fills_template(self):
        b = load("build_report")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            proc = tmp / "processed"
            raw = tmp / "raw"
            write_csv(
                proc / "table1_summary.csv",
                ["supplier", "slug", "snapshot_file", "channels_count", "channels",
                 "reference_phones_count", "mandatory_fields_count", "deadline_found",
                 "deadline_quote", "extra_requirements_count", "extra_requirements"],
                [
                    {"supplier": "Поставщик А", "slug": "astrovodokanal",
                     "snapshot_file": "astrovodokanal_2026-01-01.html", "channels_count": 3,
                     "channels": "веб-форма; e-mail; телефон", "reference_phones_count": 5,
                     "mandatory_fields_count": 3, "deadline_found": 1,
                     "deadline_quote": "до 10 числа", "extra_requirements_count": 2,
                     "extra_requirements": "формат показаний; антибот-поле"},
                    {"supplier": "Поставщик Б", "slug": "astrg",
                     "snapshot_file": "astrg_2026-01-01.html", "channels_count": 1,
                     "channels": "веб-форма", "reference_phones_count": 0,
                     "mandatory_fields_count": 1, "deadline_found": 0,
                     "deadline_quote": "", "extra_requirements_count": 0,
                     "extra_requirements": ""},
                ],
            )
            write_csv(
                proc / "table2_fields.csv",
                ["supplier", "slug", "label", "category", "input_names"],
                [{"supplier": "Поставщик А", "slug": "astrovodokanal",
                  "label": "*Телефон", "category": "телефон", "input_names": "phone"}],
            )
            write_csv(
                proc / "table3_categories.csv",
                ["category", "astrovodokanal", "astrg"],
                [{"category": "телефон", "astrovodokanal": 1, "astrg": 0}],
            )
            write_csv(
                proc / "overlap_metrics.csv",
                ["intersection", "union", "jaccard", "common_categories", "union_categories"],
                [{"intersection": 1, "union": 4, "jaccard": "0.2500",
                  "common_categories": "телефон", "union_categories": "телефон"}],
            )
            write_csv(
                raw / "meta.csv",
                ["supplier", "url", "fetch_date", "http_code", "size_bytes",
                 "sha256", "filename", "error"],
                [{"supplier": "astrovodokanal", "url": "https://example.test/a",
                  "fetch_date": "2026-01-01", "http_code": 200, "size_bytes": 10,
                  "sha256": "abc", "filename": "astrovodokanal_2026-01-01.html", "error": ""}],
            )
            html = b.render_report(
                proc, raw, ROOT / ".opencode/skills/html-report/template.html"
            )
        self.assertNotIn("{{", html)
        self.assertIn("0.2500", html)          # Жаккар из фикстуры, не из реального отчёта
        self.assertIn("https://example.test/a", html)
        self.assertIn("2026-01-01", html)
        self.assertIn("до 10 числа", html)      # цитата срока из CSV


class TestTelegramMeterBot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.b = load("telegram_meter_bot")

    def make_bot(self):
        self.sent = []
        self.submitted = []
        profile = {
            "water": {"account": "1234567890", "phone": "+70000000000", "serial": "555123"},
            "gas": {"account": "999888777", "email": "a@example.ru", "phone": "+70000000000"},
        }
        return self.b.MeterBot(
            owner_chat_id="42",
            profile=profile,
            send=lambda text: self.sent.append(text),
            submit_water=lambda readings: self.submitted.append(("water", readings)) or "OK вода",
            submit_gas=lambda readings: self.submitted.append(("gas", readings)) or "OK газ",
        )

    def test_gas_requires_confirmation_before_submit(self):
        bot = self.make_bot()
        bot.handle_text("42", "/gas 123")
        self.assertEqual(self.submitted, [])
        self.assertIn("123", self.sent[-1])
        bot.handle_text("42", "ДА")
        self.assertEqual(self.submitted, [("gas", {"reading": "123"})])
        self.assertIn("OK газ", self.sent[-1])

    def test_stranger_ignored_and_cancel(self):
        bot = self.make_bot()
        self.assertEqual(bot.handle_text("999", "/gas 123"), "")
        bot.handle_text("42", "/gas 123")
        bot.handle_text("42", "НЕТ")
        self.assertEqual(self.submitted, [])

    def test_water_two_values_comma_normalized(self):
        bot = self.make_bot()
        bot.handle_text("42", "/water 12,5 7.25")
        bot.handle_text("42", "да")
        self.assertEqual(
            self.submitted,
            [("water", {"cold": "12.5", "hot": "7.25"})],
        )

    def test_plain_gas_and_water_variables(self):
        bot = self.make_bot()
        bot.handle_text("42", "газ 456")
        bot.handle_text("42", "ДА")
        self.assertEqual(self.submitted, [("gas", {"reading": "456"})])
        bot.handle_text("42", "вода 10 20")
        bot.handle_text("42", "ДА")
        self.assertEqual(self.submitted[-1], ("water", {"cold": "10", "hot": "20"}))

    def test_water_single_number(self):
        bot = self.make_bot()
        bot.handle_text("42", "вода 42")
        bot.handle_text("42", "ДА")
        self.assertEqual(self.submitted, [("water", {"cold": "42"})])

    def test_no_separate_water_cold_hot_commands(self):
        bot = self.make_bot()
        reply = bot.handle_text("42", "/water_cold 123")
        self.assertEqual(self.submitted, [])
        self.assertIn("/water", reply)
        self.assertIsNone(bot.draft if hasattr(bot, "draft") else None)

    def test_gas_rejects_decimal(self):
        bot = self.make_bot()
        reply = bot.handle_text("42", "/gas 12.5")
        self.assertIn("целое", reply)
        self.assertEqual(self.submitted, [])

    def test_water_payload_fields(self):
        captured = {}

        class Resp:
            status = 200
            def read(self): return b"<div>ok</div>"
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def opener(request, timeout=None):
            captured["url"] = request.full_url
            captured["data"] = request.data.decode()
            return Resp()

        profile = {"account": "1234567890", "phone": "+70000000000", "serial": "555123"}
        # первый вызов opener — GET страницы (cookies), второй — POST формы
        calls = []

        def opener2(request, timeout=None):
            calls.append(request)
            if len(calls) == 2:
                captured["data"] = request.data.decode()
            return Resp()

        result = self.b.submit_water(profile, {"cold": "12.5"}, opener2)
        self.assertIn("account_number=1234567890", captured["data"])
        self.assertIn("serialCold", captured["data"])
        self.assertIn("meterCold", captured["data"])
        self.assertEqual(result, "OK вода: форма принята")

    def test_gas_payload_fields(self):
        page = (
            '<input type="hidden" name="_wpcf7" value="14220">'
            '<input type="hidden" name="_wpcf7_version" value="6.2.6">'
            '<input type="hidden" name="text-honey-time-start" value="1700000000">'
            '<input type="hidden" name="text-honey-time-check" value="60">'
        ).encode()
        captured = {}

        class Resp:
            status = 200
            def __init__(self, body): self.body = body
            def read(self): return self.body
            def __enter__(self): return self
            def __exit__(self, *a): return False

        calls = []

        def opener(request, timeout=None):
            calls.append(request)
            if len(calls) == 1:
                return Resp(page)
            captured["url"] = request.full_url
            captured["data"] = request.data.decode()
            return Resp(b'{"status":"mail_sent"}')

        profile = {"account": "999888777", "email": "a@example.ru", "phone": "+70000000000"}
        result = self.b.submit_gas(profile, {"reading": "123"}, opener, today="2026-12-19")
        self.assertIn("lic_number=999888777", captured["data"])
        self.assertIn("pokaz_pribor=123", captured["data"])
        self.assertIn("date-226=2026-12-19", captured["data"])
        self.assertIn("text-honey=", captured["data"])
        self.assertEqual(result, "OK газ: форма принята")


class TestReminder15(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.b = load("telegram_meter_bot")

    def test_due_logic(self):
        import datetime as dt
        at = lambda d, h=10: dt.datetime(2026, 12, d, h, 0)
        # 15-е, после 09:00, ещё не отправляли в этом месяце — пора
        self.assertTrue(self.b.reminder_due(at(15), None))
        # раньше 09:00 — рано
        self.assertFalse(self.b.reminder_due(at(15, 8), None))
        # уже отправляли сегодня — дубля нет
        self.assertFalse(self.b.reminder_due(at(15), dt.date(2026, 12, 15)))
        # не 15-е число — рано
        self.assertFalse(self.b.reminder_due(dt.datetime(2026, 12, 16, 10, 0), None))

    def test_check_reminder_sends_once_and_persists(self):
        import datetime as dt
        import tempfile
        sent = []
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "reminder_state.txt"
            now = dt.datetime(2026, 12, 15, 10, 0)
            self.assertTrue(self.b.check_reminder(now, state, sent.append))
            self.assertFalse(self.b.check_reminder(now, state, sent.append))
        self.assertEqual(sent, ["<b>Необходимо передать показания ЖКУ!</b>"])

    def test_config_day_and_time(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "env"
            cfg.write_text(
                "TELEGRAM_BOT_TOKEN=token123\nTELEGRAM_CHAT_ID=42\n"
                "REMINDER_DAY=15\nREMINDER_TIME=09:30\n",
                encoding="utf-8",
            )
            token, chat_id, day, at = self.b.load_config(cfg)
        self.assertEqual((token, chat_id, day, at), ("token123", "42", 15, "09:30"))


if __name__ == "__main__":
    unittest.main()
