"""load_semester updates a semester in place instead of delete-and-reload."""

import os
import tempfile
from pathlib import Path

import pandas as pd
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from tcf_website.models import Instructor, Section, Semester

COLUMNS = [
    "ClassNumber",
    "Mnemonic",
    "Number",
    "Section",
    "Type",
    "Units",
    "Instructor1",
    "Instructor2",
    "Instructor3",
    "Instructor4",
    "Days1",
    "Days2",
    "Days3",
    "Days4",
    "Title",
    "Topic",
    "Description",
    "Disciplines",
    "Cost",
]


def write_csv(path, class_numbers, instructor="Ada Lovelace"):
    rows = [
        {
            "ClassNumber": number,
            "Mnemonic": "CS",
            "Number": "1110",
            "Section": f"{number:03d}",
            "Type": "Lecture",
            "Units": "3",
            "Instructor1": instructor,
            "Title": "Intro",
        }
        for number in class_numbers
    ]
    pd.DataFrame(rows, columns=COLUMNS).to_csv(path, index=False)


class LoadSemesterInPlaceTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        (Path(tmp.name) / "fetched").mkdir()
        self.csv = Path(tmp.name) / "fetched" / "2099_fall.csv"
        old_cwd = os.getcwd()
        os.chdir(tmp.name)
        self.addCleanup(os.chdir, old_cwd)

    def load(self):
        call_command("load_semester", "2099_fall")

    def sections(self):
        return Section.objects.filter(semester=Semester.objects.get(year=2099))

    def test_reload_keeps_sections_replaces_instructors_and_drops_stale(self):
        write_csv(self.csv, range(1, 11))
        self.load()
        kept = self.sections().get(sis_section_number=1)

        write_csv(self.csv, range(1, 10), instructor="Grace Hopper")
        self.load()

        self.assertEqual(self.sections().count(), 9)
        self.assertFalse(self.sections().filter(sis_section_number=10).exists())
        reloaded = self.sections().get(sis_section_number=1)
        self.assertEqual(reloaded.pk, kept.pk)
        self.assertEqual([i.last_name for i in reloaded.instructors.all()], ["Hopper"])
        self.assertTrue(Instructor.objects.filter(last_name="Lovelace").exists())

    def test_truncated_csv_deletes_nothing(self):
        write_csv(self.csv, range(1, 11))
        self.load()

        write_csv(self.csv, range(1, 3), instructor="Grace Hopper")
        with self.assertRaises(CommandError):
            self.load()

        self.assertEqual(self.sections().count(), 10)
        # The rejected load rolled back, so no section picked up the new instructor.
        for section in self.sections():
            self.assertEqual(
                [i.last_name for i in section.instructors.all()], ["Lovelace"]
            )
