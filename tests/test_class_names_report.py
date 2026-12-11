from datetime import date

from arbox_sync import arbox_client, boostapp_client
from arbox_sync.cli import class_name_report


def test_arbox_class_names_reads_every_class():
    classes = [{"box_categories": {"name": "CrossFit"}}, {"box_categories": {"name": "Core Mobility"}}, {}]
    assert arbox_client.class_names(classes) == ["CrossFit", "Core Mobility", ""]


def test_boostapp_class_names_keeps_only_that_day():
    day = date(2026, 12, 13)
    classes = [{"className": "Strongman", "startDate": "2026-12-13"},
               {"className": "CrossFit", "startDate": "2026-12-14"}]
    assert boostapp_client.class_names(classes, day) == ["Strongman"]


def test_report_groups_names_by_type_once_each():
    report = class_name_report({
        "Arbox": ["CrossFit", "Core Mobility", "CrossFit", ""],
        "Even Yehuda": ["Strongman", "CrossFit", "Weightlifting"],
    })
    assert report == [
        f"{'Strength Training':<18} Strongman  (Even Yehuda)",
        f"{'Strength Training':<18} Weightlifting  (Even Yehuda)",
        f"{'Mobility':<18} Core Mobility  (Arbox)",
        f"{'HIIT':<18} CrossFit  (Arbox, Even Yehuda)",
        f"{'?':<18} (no class name found)  (Arbox)",
    ]
