#!/usr/bin/env python3
"""Download one semester CSV from public thecourseforum/tCF-data into fetched/.

Not a Django management command. Used by the Load course data ECS workflow
(and fine to run locally). Prints the resolved semester on stdout (one line)
so callers can pass it to load_semester. Progress goes to stderr.

Usage:
  python scripts/fetch_course_csv.py
  python scripts/fetch_course_csv.py 2026_fall

Environment:
  COURSE_DATA_REPO_URL      default https://github.com/thecourseforum/tCF-data.git
  COURSE_DATA_REPO_BRANCH   must be main (default main)
  DJANGO_SETTINGS_MODULE    default tcf_core.settings.prod
"""

from __future__ import annotations

import os
import re
import sys

_SEMESTER = re.compile(r"^[0-9]{4}_[A-Za-z]+$")


def _setup_django() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tcf_core.settings.prod")
    import django

    django.setup()


def main(argv: list[str]) -> int:
    if len(argv) > 2:
        print("usage: fetch_course_csv.py [year_season]", file=sys.stderr)
        return 2

    _setup_django()
    from tcf_website.course_csv import (
        CourseCsvError,
        download_semester_csv,
        resolve_repo_settings,
    )
    from tcf_website.utils import current_semester, sis_term_code

    semester = argv[1] if len(argv) == 2 else current_semester()
    if semester in {"ALL_DANGEROUS", "FIX_LAST_TAUGHT_SEMESTERS"}:
        print(f"refusing {semester}", file=sys.stderr)
        return 2
    if not _SEMESTER.match(semester) or sis_term_code(semester) is None:
        print("semester must look like 2026_fall", file=sys.stderr)
        return 2

    try:
        _, branch = resolve_repo_settings()
    except CourseCsvError as error:
        print(str(error), file=sys.stderr)
        return 2

    year, _, season = semester.partition("_")
    git_path = f"data/{year}_{season.lower()}.csv"
    print(
        f"Downloading {git_path} from thecourseforum/tCF-data ({branch}).",
        file=sys.stderr,
    )
    try:
        dest, _, row_count = download_semester_csv(
            semester,
            user_agent="theCourseForum2-fetch_course_csv",
        )
    except CourseCsvError as error:
        print(str(error), file=sys.stderr)
        return 1

    print(f"Wrote {dest} ({row_count} sections)", file=sys.stderr)
    print(semester)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
