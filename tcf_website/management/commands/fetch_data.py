"""Download one semester CSV from the course-data repository.

This command does not call SIS.

Usage:
docker compose exec devcontainer uv run python manage.py fetch_data
docker compose exec devcontainer uv run python manage.py fetch_data "<year>_<season>"

With no argument, the semester comes from today's date.

The CSV lives in https://github.com/thecourseforum/tCF-data on branch
main, as data/<year>_<season>.csv. COURSE_DATA_REPO_URL and
COURSE_DATA_REPO_BRANCH override that.
"""

from django.core.management.base import BaseCommand, CommandError

from tcf_website.course_csv import (
    CourseCsvError,
    download_semester_csv,
    resolve_repo_settings,
)
from tcf_website.utils import current_semester, sis_term_code


class Command(BaseCommand):
    """Download the CSV the data-repo bot committed for one semester."""

    help = (
        "Download data/<year>_<season>.csv from thecourseforum/tCF-data "
        "(branch main). Does not call SIS. "
        "load_semester reads this file from fetched/ when it is present."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "semester",
            nargs="?",
            type=str,
            help=(
                "Semester in format <year>_<season> (e.g. 2026_fall). "
                "Defaults to the semester for today's date."
            ),
        )

    def handle(self, *args, **options):
        semester = options["semester"] or current_semester()
        term = sis_term_code(semester)
        if term is None:
            raise CommandError(
                "Argument given in improper format. "
                "Give an argument in format: <year>_<season>"
            )

        try:
            _, branch = resolve_repo_settings()
            year, _, season = semester.partition("_")
            git_path = f"data/{year}_{season.lower()}.csv"
            self.stdout.write(
                f"Downloading {git_path} from thecourseforum/tCF-data ({branch})."
            )
            dest, _, row_count = download_semester_csv(
                semester,
                user_agent="theCourseForum2-fetch_data",
            )
        except CourseCsvError as error:
            raise CommandError(str(error)) from error

        self.stdout.write(self.style.SUCCESS(f"Wrote {dest}"))
        self.stdout.write(f"term {term}\nsections {row_count}\n")
