import datetime
import json

from reports import csv_export, html_export, json_export, markdown_export, text_export

ROWS = [{"date": datetime.date(2026, 5, 5), "item": "Taxi & tip", "amount": 23.5}]


def test_csv_export():
    assert csv_export.export(ROWS) == "date,item,amount\n2026-05-05,Taxi & tip,23.50\n"


def test_json_export():
    assert json.loads(json_export.export(ROWS)) == [
        {"date": "2026-05-05", "item": "Taxi & tip", "amount": 23.5}
    ]


def test_html_export_escapes_items():
    assert "<td>Taxi &amp; tip</td>" in html_export.export(ROWS)


def test_markdown_export():
    assert "| 2026-05-05 | Taxi & tip | 23.50 |" in markdown_export.export(ROWS)


def test_text_export():
    assert text_export.export(ROWS).startswith("2026-05-05  Taxi & tip")
