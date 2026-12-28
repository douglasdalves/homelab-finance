"""Exercise storage with isolated configuration and synthetic records."""

import json
import os
import runpy
import tempfile
import unittest
from contextlib import closing
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]


def load_server(**env):
    with patch.dict(os.environ, clear=True, **env):
        app = runpy.run_path(str(ROOT / "src/finance_app/server.py"))
        app["validate_storage"]()
        return app


class StorageTests(unittest.TestCase):
    def test_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp).resolve()
            for base in (None, directory):
                for db in (None, directory / "custom.db"):
                    env = {}
                    if base:
                        env["FINANCE_DATA_DIR"] = str(base)
                    if db:
                        env["FINANCE_DB_PATH"] = str(db)
                    with self.subTest(env=env):
                        app = load_server(**env)
                        data = base or ROOT
                        self.assertEqual(
                            app["DATABASE_FILE"], db or data / "finance.db"
                        )
                        self.assertEqual(
                            app["INVESTMENTS_FILE"], data / "investments.json"
                        )
                        self.assertEqual(
                            app["FIXED_INCOME_FILE"], data / "fixed_income.json"
                        )

    def test_invalid_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            for path in ("", ROOT / "web", Path(tmp) / "missing"):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    load_server(FINANCE_DATA_DIR=str(path))
            with patch("tempfile.TemporaryFile", side_effect=PermissionError):
                with self.assertRaises(PermissionError):
                    load_server(FINANCE_DATA_DIR=tmp)

    def test_reopen(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = load_server(FINANCE_DATA_DIR=tmp)
            with closing(app["connect_database"]()) as db:
                db.execute("CREATE TABLE sample (value INTEGER)")
                db.execute("INSERT INTO sample VALUES (42)")
                db.commit()
            day = "2026-01-01"
            stock = {"d": day, "c": "C", "a": "A", "t": "C", "q": 1, "p": 2}
            item = {
                "b": "B",
                "p": "P",
                "e": "E",
                "m": "",
                "r": "",
                "q": 1,
                "price": 2,
                "net": 2,
                "gross": 2,
            }
            for route, record in (
                ("investments", stock),
                ("fixed-income", {"d": day, "items": [item]}),
            ):
                body = json.dumps([record]).encode()
                handler = Mock(path=f"/api/{route}", rfile=BytesIO(body))
                handler.headers = {"Content-Length": str(len(body))}
                app["FinanceHandler"].do_POST(handler)
            reopened = load_server(FINANCE_DATA_DIR=tmp)
            with closing(reopened["connect_database"]()) as db:
                self.assertEqual(
                    db.execute("SELECT value FROM sample").fetchone(), (42,)
                )
            for key in ("INVESTMENTS_FILE", "FIXED_INCOME_FILE"):
                records = json.loads(reopened[key].read_text(encoding="utf-8"))
                self.assertEqual(records[0]["d"], day)
