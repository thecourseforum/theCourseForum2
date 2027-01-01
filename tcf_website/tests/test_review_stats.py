"""Tests for denormalized review statistics (issue #982).

Covers signal-driven maintenance of CourseStats / CourseInstructorStats on review
create / edit / delete, hidden-review exclusion, stored-vs-live equivalence, and the
``recompute_review_stats`` backfill command.
"""

from django.core.management import call_command
from django.test import TestCase

from ..models import (
    CourseInstructorStats,
    CourseStats,
    Review,
)
from .test_utils import setup


class ReviewStatsSignalTests(TestCase):
    """Signals keep stored stats in sync with reviews."""

    def setUp(self):
        setup(self)

    def test_course_stats_created_on_review_create(self):
        """Creating reviews (in setup) populates a CourseStats row."""
        stats = CourseStats.objects.get(course=self.course)
        # course has review1 + review2 (both non-hidden).
        self.assertEqual(stats.review_count, 2)
        expected_difficulty = (self.review1.difficulty + self.review2.difficulty) / 2
        self.assertAlmostEqual(stats.average_difficulty, expected_difficulty, places=4)

    def test_course_instructor_stats_created(self):
        """A (course, instructor) stats row is populated for the pair."""
        stats = CourseInstructorStats.objects.get(
            course=self.course, instructor=self.instructor
        )
        self.assertEqual(stats.review_count, 2)

    def test_stored_matches_live_rating(self):
        """Course.average_rating() (stored) equals the historic live formula."""
        expected = (self.review1.average() + self.review2.average()) / 2
        self.assertAlmostEqual(self.course.average_rating(), expected, places=4)

    def test_instructor_stored_matches_live(self):
        """Instructor per-course averages read from stored stats correctly."""
        expected_difficulty = (self.review1.difficulty + self.review2.difficulty) / 2
        self.assertAlmostEqual(
            self.instructor.average_difficulty_for_course(self.course),
            expected_difficulty,
            places=4,
        )
        expected_reading = (
            self.review1.amount_reading + self.review2.amount_reading
        ) / 2
        self.assertAlmostEqual(
            self.instructor.average_reading_hours_for_course(self.course),
            expected_reading,
            places=4,
        )

    def test_stats_update_on_review_edit(self):
        """Editing a review recomputes the stored averages."""
        self.review1.difficulty = 3
        self.review1.save()
        stats = CourseStats.objects.get(course=self.course)
        expected = (3 + self.review2.difficulty) / 2
        self.assertAlmostEqual(stats.average_difficulty, expected, places=4)

    def test_stats_removed_when_last_review_deleted(self):
        """Deleting all reviews removes the stats rows (no stale data)."""
        self.review1.delete()
        self.review2.delete()
        self.assertFalse(CourseStats.objects.filter(course=self.course).exists())
        self.assertFalse(
            CourseInstructorStats.objects.filter(
                course=self.course, instructor=self.instructor
            ).exists()
        )
        # Read path falls back to live computation → None with no reviews.
        self.assertIsNone(self.course.average_rating())
        self.assertIsNone(self.course.average_difficulty())

    def test_hidden_review_excluded(self):
        """Hidden reviews do not contribute to the stored averages."""
        self.review1.hidden = True
        self.review1.save()
        stats = CourseStats.objects.get(course=self.course)
        self.assertEqual(stats.review_count, 1)
        self.assertAlmostEqual(
            stats.average_difficulty, self.review2.difficulty, places=4
        )

    def test_review_move_updates_both_targets(self):
        """Re-pointing a review to another course fixes both old and new stats."""
        # review1/review2 are on self.course; move review1 to self.course2.
        self.review1.course = self.course2
        self.review1.save()

        old_stats = CourseStats.objects.get(course=self.course)
        self.assertEqual(old_stats.review_count, 1)  # only review2 remains

        new_stats = CourseStats.objects.get(course=self.course2)
        # course2 originally had review3 + review4; now also review1.
        self.assertEqual(new_stats.review_count, 3)

    def test_read_through_same_instance_not_stale_after_change(self):
        """A later read through the same Course instance reflects a review change.

        ``Course.stats`` is a reverse one-to-one relation Django caches on the
        instance. The stored read path must query fresh, or a review edit (applied
        to the DB row via signals) would stay masked by the cached row for the life
        of that instance (regression for the issue #982 denormalization).
        """
        # Prime the read path so any cached relation is populated on self.course.
        self.assertAlmostEqual(
            self.course.average_difficulty(),
            (self.review1.difficulty + self.review2.difficulty) / 2,
            places=4,
        )
        # Hiding review1 drops it from the aggregate; the signal updates the row.
        self.review1.hidden = True
        self.review1.save()
        # Same instance must now see the recomputed average, not the stale cache.
        self.assertAlmostEqual(
            self.course.average_difficulty(), self.review2.difficulty, places=4
        )
        self.assertAlmostEqual(
            self.course.average_rating(), self.review2.average(), places=4
        )


class RecomputeReviewStatsCommandTests(TestCase):
    """The backfill command rebuilds all stats from existing reviews."""

    # Review field -> the stored stats column it is averaged into. Defined here
    # independently of the production mapping so a wrong aggregate-to-column
    # mapping in the source would be caught rather than mirrored.
    _STAT_FIELD_MAP = {
        "instructor_rating": "average_instructor_rating",
        "difficulty": "average_difficulty",
        "recommendability": "average_recommendability",
        "enjoyability": "average_enjoyability",
        "hours_per_week": "average_hours_per_week",
        "amount_reading": "average_amount_reading",
        "amount_writing": "average_amount_writing",
        "amount_group": "average_amount_group",
        "amount_homework": "average_amount_homework",
    }

    def setUp(self):
        setup(self)

    def _assert_stats_row_matches(self, stats, reviews):
        """Every stored column on ``stats`` equals an independent aggregate of ``reviews``.

        Checks ``review_count`` and every average field, so an incorrect count,
        average, or field mapping fails. ``None`` averages (no non-null values)
        are matched against ``None``, mirroring Django's ``Avg`` semantics.
        """
        reviews = list(reviews)
        self.assertEqual(stats.review_count, len(reviews))
        for review_field, stat_column in self._STAT_FIELD_MAP.items():
            values = [
                getattr(r, review_field)
                for r in reviews
                if getattr(r, review_field) is not None
            ]
            expected = sum(values) / len(values) if values else None
            actual = getattr(stats, stat_column)
            if expected is None:
                self.assertIsNone(
                    actual, msg=f"{stat_column} should be None (no values)"
                )
            else:
                self.assertAlmostEqual(
                    actual,
                    expected,
                    places=4,
                    msg=f"{stat_column} should average review.{review_field}",
                )

    def test_backfill_matches_signal_maintained_state(self):
        """After wiping and re-running the command, stats match live aggregates."""
        # Wipe stored rows to simulate a pre-backfill DB.
        CourseStats.objects.all().delete()
        CourseInstructorStats.objects.all().delete()

        call_command("recompute_review_stats")

        # Every course with non-hidden reviews should now have a stats row whose
        # difficulty matches a direct live aggregate.
        for review in Review.objects.filter(hidden=False).exclude(course__isnull=True):
            stats = CourseStats.objects.get(course=review.course)
            live = Review.objects.filter(
                course=review.course, hidden=False
            ).values_list("difficulty", flat=True)
            self.assertAlmostEqual(
                stats.average_difficulty, sum(live) / len(live), places=4
            )

    def test_backfill_creates_expected_pair_rows(self):
        """Backfill creates one CourseInstructorStats per (course, instructor) pair."""
        CourseInstructorStats.objects.all().delete()
        call_command("recompute_review_stats")
        # instructor teaches course, course2, course3, course4 (reviews 1-6).
        pairs = set(
            Review.objects.filter(hidden=False)
            .exclude(course__isnull=True)
            .exclude(instructor__isnull=True)
            .values_list("course_id", "instructor_id")
        )
        self.assertEqual(CourseInstructorStats.objects.count(), len(pairs))

    def test_backfill_rows_match_independent_aggregates(self):
        """Every backfilled row matches independently computed counts and averages.

        Compares complete rows (not just one field) for both backfill paths: the
        course rollup keyed by course, and the pair rollup keyed by
        ``(course, instructor)``. The fixture uses distinct per-field review values,
        so a wrong aggregate-to-column mapping produces a different expected value
        and fails here.
        """
        CourseStats.objects.all().delete()
        CourseInstructorStats.objects.all().delete()
        call_command("recompute_review_stats")

        # Course-level rollup: one row per course, across all instructors.
        course_rows = CourseStats.objects.all()
        self.assertTrue(course_rows.exists())
        for stats in course_rows:
            self._assert_stats_row_matches(
                stats, Review.objects.filter(course=stats.course, hidden=False)
            )

        # Pair-level rollup: one row per (course, instructor).
        pair_rows = CourseInstructorStats.objects.all()
        self.assertTrue(pair_rows.exists())
        for stats in pair_rows:
            self._assert_stats_row_matches(
                stats,
                Review.objects.filter(
                    course=stats.course, instructor=stats.instructor, hidden=False
                ),
            )
