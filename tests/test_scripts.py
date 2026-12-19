import importlib.util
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


if __name__ == "__main__":
    unittest.main()
