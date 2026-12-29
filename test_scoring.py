"""Запуск: python -m unittest discover tests. Тесты портят только копии исходных строк в памяти."""
import io
import re
import sys
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import scoring as s  # noqa: E402

BASE = pd.read_csv(s.DATA_PATH, dtype=str)


def run(df):
    data, warnings = s.load_data(io.BytesIO(df.to_csv(index=False).encode()))
    return (None if data.empty else s.score(data)), warnings


class ScoringTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.y = s.score(s.load_data()[0])

    def test_results_file(self):
        saved = pd.read_csv(s.RESULTS_PATH, dtype=str)
        self.assertEqual(list(saved.columns), ["TRANSACTION_ID", "RISK_SCORE"])
        self.assertEqual(list(saved.TRANSACTION_ID), list(BASE.transaction_id))
        self.assertTrue(s.check_consistency(self.y)[0])

    def test_contributions_sum_to_score(self):
        for row in self.y.itertuples():
            self.assertEqual(sum(v for _, v, _ in row.parts), row.risk_score)
            self.assertIn(len(row.reasons.split(" | ")), (1, 2, 3))
            self.assertTrue(0 <= row.risk_score <= 100)

    def test_context_alone_never_reaches_queue(self):
        self.assertLess(self.y[self.y.signals == ""].risk_score.max(), s.MIN_THRESHOLD)

    def test_own_signal_uses_past_only(self):
        """Операции после момента T не меняют признак для операций до T."""
        full = self.y[self.y.signals.str.contains("mismatch")]
        self.assertTrue(len(full))
        cut = full.timestamp.sort_values().iloc[len(full) // 2]
        past = s.score(s.load_data()[0].query("timestamp <= @cut"))
        self.assertEqual(set(past[past.signals.str.contains("mismatch")].transaction_id),
                         set(full[full.timestamp <= cut].transaction_id))

    def test_dirty_values(self):
        d = BASE.copy()
        d.loc[::7, "timestamp"] = "bad"
        d.loc[::11, "amount"] = ""
        d.loc[::13, "sender_account"] = ""
        d.loc[::19, "amount"] = "inf"
        y, warnings = run(d)
        self.assertEqual(len(y), 1000)
        self.assertTrue(warnings)

    def test_duplicates_and_tiny_files(self):
        self.assertEqual(len(run(pd.concat([BASE, BASE.iloc[800:810]]))[0]), 1010)
        self.assertEqual(len(run(BASE.iloc[:1])[0]), 1)
        self.assertEqual(len(run(BASE.drop(columns="city"))[0]), 1000)

    def test_clear_errors(self):
        for bad in (BASE.iloc[:0], BASE.drop(columns="amount")):
            y, warnings = run(bad)
            self.assertIsNone(y)
            self.assertTrue(warnings[0])
        self.assertTrue(s.load_data(io.BytesIO(b""))[1])

    def test_semicolon_and_uppercase(self):
        text = BASE.rename(columns=str.upper).to_csv(index=False, sep=";")
        data, _ = s.load_data(io.BytesIO(text.encode()))
        self.assertEqual(len(data), 1000)

    def test_results_shape_and_range(self):
        text = s.RESULTS_PATH.read_text(encoding="utf-8")
        lines = text.strip().split("\n")
        self.assertEqual(lines[0], "TRANSACTION_ID,RISK_SCORE")
        self.assertEqual(len(lines), 1001)
        self.assertTrue(all(len(x.split(",")) == 2 and 0 <= int(x.split(",")[1]) <= 100 for x in lines[1:]))
        self.assertEqual(s.results_csv(self.y), text)

    def test_raw_discount_final(self):
        y = self.y
        self.assertTrue(((y.raw_score - y.discount).clip(0, 100) == y.final_score).all())
        self.assertTrue((y.final_score == y.risk_score).all())
        self.assertTrue((y[y.exception_flag == "salary_candidate"].discount == 30).all())

    def test_large_single_outlier(self):
        row = self.y.set_index("transaction_id").loc["T000277"]
        self.assertEqual(row.review_flag, s.OUTLIER_FLAG)
        self.assertIn(s.OUTLIER_NOTE, row.reasons)
        flagged = self.y[self.y.review_flag != ""]
        self.assertFalse(flagged.signals.str.contains("chain|relay|fan_out|spike|loop").any())

    def test_broken_csv(self):
        samples = [b"", b"\x00\x01\x02", b"just text", b'a,"b\n1,2',
                   b"transaction_id,timestamp,sender_account,receiver_account,amount\n",
                   b"transaction_id,timestamp,sender_account,receiver_account,amount\nT1,x,,,abc\nT2,1,2,3,4,5,6\n"]
        for raw in samples:
            data, warnings = s.load_data(io.BytesIO(raw))
            if data.empty:
                self.assertTrue(warnings, raw)
            else:
                self.assertTrue(s.score(data).risk_score.between(0, 100).all())


class UiTest(unittest.TestCase):
    """Запускает само приложение и сравнивает таблицу на странице с results.csv."""

    def open(self, page):
        from streamlit.testing.v1 import AppTest
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
        app.session_state["page"] = page
        app.run()
        self.assertFalse(app.exception)
        return app

    def test_ui_table_equals_results_file(self):
        shown = self.open("Экспорт").dataframe[0].value
        saved = pd.read_csv(s.RESULTS_PATH, dtype={"TRANSACTION_ID": str})
        self.assertEqual(list(shown.columns), list(saved.columns))
        self.assertEqual(shown.values.tolist(), saved.values.tolist())

    def test_every_page_opens(self):
        for page in ("Разбор дел", "Крупные суммы", "Операция", "Граф связей", "Счёт",
                     "Пороги и исключения", "Экспорт"):
            self.open(page)


class PackageTest(unittest.TestCase):
    def test_graph_template_and_no_duplicate_files(self):
        import graph
        data = {"nodes": [], "edges": [], "cases": [], "status": {"source": "x", "threshold": 70}}
        self.assertIn("trace-graph-4", graph.html(data, {"bg": "#000"}))
        copies = [p.name for p in ROOT.rglob("*") if re.search(r" \(\d+\)\.\w+$", p.name)]
        self.assertEqual(copies, [], "Удалите дубли скачанных файлов")


if __name__ == "__main__":
    unittest.main()
