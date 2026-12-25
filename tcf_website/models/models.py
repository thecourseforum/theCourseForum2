"""TCF Database models."""

from typing import Any

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.contrib.postgres.indexes import GinIndex
from django.core.paginator import Page
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import (
    Avg,
    CharField,
    Exists,
    ExpressionWrapper,
    F,
    FilteredRelation,
    FloatField,
    IntegerField,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Sum,
    Value,
    fields,
)
from django.db.models.functions import Abs, Coalesce, Concat, Round
from django.utils import timezone

from tcf_website.pagination import SECTION_DAY_CODE_TO_SECTIONTIME_FIELD, paginate

# Rolling window shared across catalog browse, search, and department pages.
CATALOG_YEAR_WINDOW = 5


class School(models.Model):
    """School model.

    Has many departments.
    """

    # School name. Required.
    name = models.CharField(max_length=255, unique=True)
    # Description of school. Optional.
    description = models.TextField(blank=True)
    # Website URL. Optional.
    website = models.URLField(blank=True)

    def __str__(self):
        """String representation of School."""
        return self.name


class Department(models.Model):
    """Department model.

    Belongs to a School.
    Has many Subdepartments.
    Has many Instructors.
    """

    # Department name. Required.
    name = models.CharField(max_length=255)
    # Department description. Optional.
    description = models.TextField(blank=True)
    # Website URL. Optional.
    website = models.URLField(blank=True)

    # School foreign key. Required.
    school = models.ForeignKey(School, on_delete=models.CASCADE)

    def __str__(self):
        return self.name

    def fetch_recent_courses(self, latest_only: bool = True):
        """Return department courses with stats annotated.

        latest_only=True  → current semester only
        latest_only=False → last 5 years (catalog window)
        """
        if latest_only:
            qs_filter = {
                "subdepartment__department": self,
                "semester_last_taught": Semester.latest(),
            }
        else:
            qs_filter = {
                "subdepartment__department": self,
                "semester_last_taught__year__gte": timezone.now().year
                - CATALOG_YEAR_WINDOW,
            }
        return (
            Course.with_stats()
            .filter(**qs_filter)
            .order_by("number", "subdepartment__name")
        )

    def sort_courses_by_key(
        self, annotation, reverse: bool = False, latest_only: bool = True
    ):
        """Sort recent courses by key `annotation`"""
        sort_order = ("-" if reverse else "") + "sort_value"
        return (
            self.fetch_recent_courses(latest_only)
            .annotate(sort_value=Round(annotation, 10))
            .order_by(sort_order, "number", "subdepartment__name")
        )

    def sort_courses(
        self, sort_type: str, order: str = "asc", latest_only: bool = True
    ):
        """Sort courses by `sort_type`"""
        reverse = order != "asc"
        match sort_type:
            case "course_id":
                qs = self.fetch_recent_courses(latest_only)
                return qs[::-1] if reverse else qs
            case "rating":
                # Sort on the stored-stat annotation with_stats() already displays,
                # so the sort value and the shown value come from the same source
                # instead of re-aggregating every Review per request (issue #982).
                annotation = Coalesce(
                    F("average_rating"),
                    Value(0) if reverse else Value(5.1),
                    output_field=FloatField(),
                )
            case "difficulty":
                annotation = Coalesce(
                    F("average_difficulty"),
                    Value(0) if reverse else Value(5.1),
                    output_field=FloatField(),
                )
            case "gpa":
                annotation = Coalesce(
                    Avg("coursegrade__average"),
                    Value(0) if reverse else Value(4.1),
                    output_field=FloatField(),
                )

        return self.sort_courses_by_key(annotation, reverse, latest_only)

    def get_paginated_department_courses(
        self, sort_type: str, order: str, page_number=1, latest_only: bool = True
    ) -> "Page[Course]":
        """Generate sorted, paginated courses"""
        return paginate(self.sort_courses(sort_type, order, latest_only), page_number)

    class Meta:
        indexes = [
            models.Index(fields=["school"]),
        ]

        constraints = [
            models.UniqueConstraint(
                fields=["name", "school"], name="unique departments per school"
            )
        ]


# e.g. CREO in French department or ENCW in English


class Subdepartment(models.Model):
    """Subdepartment model.

    Belongs to a Department.
    Has many Courses.
    """

    # Subdepartment name. Required.
    name = models.CharField(max_length=255)
    # Subdepartment description. Optional.
    description = models.TextField(blank=True)
    # Subdepartment mnemonic. Required.
    mnemonic = models.CharField(max_length=255, unique=True)

    # Department foreign key. Required.
    department = models.ForeignKey(Department, on_delete=models.CASCADE)

    def __str__(self):
        return f"{self.mnemonic} - {self.name}"

    def has_current_course(self):
        """Return True if subdepartment has a course in current semester."""
        return self.course_set.filter(section__semester=Semester.latest()).exists()

    class Meta:
        indexes = [
            models.Index(fields=["department"]),
        ]

        constraints = [
            models.UniqueConstraint(
                fields=["mnemonic", "department"],
                name="unique subdepartment mnemonics per department",
            )
        ]


class ClubCategory(models.Model):
    """ClubCategory model.

    Has many Clubs.
    """

    # Human name
    name = models.CharField(max_length=255, unique=True)
    description = models.TextField(blank=True)
    # slug for routing in the existing course URL
    slug = models.SlugField(max_length=255, unique=True)

    def __str__(self):
        return self.name


class Club(models.Model):
    """Club model.

    Belongs to a ClubCategory.
    Has many Reviews.
    """

    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    category = models.ForeignKey(ClubCategory, on_delete=models.CASCADE)
    combined_name = models.CharField(max_length=255, blank=True, editable=False)
    application_required = models.BooleanField(default=False)
    photo_url = models.CharField(max_length=255, blank=True)
    meeting_time = models.CharField(max_length=255, blank=True)

    def save(self, *args, **kwargs):
        # maintain combined_name for trigram search
        self.combined_name = self.name
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name

    class Meta:
        indexes = [
            GinIndex(
                fields=["combined_name"],
                opclasses=["gin_trgm_ops"],
                name="club_combined_name",
            ),
        ]


class User(AbstractUser):
    """User model.

    Has many Reviews.
    """

    # User computing ID. Not required by database schema, but is
    # necessary. Should be created during authentication pipeline.
    computing_id = models.CharField(max_length=20, unique=True, blank=True)
    # User graduation year. Not required by database schema, but is
    # necessary. Should be created during authentication pipeline.
    graduation_year = models.IntegerField(
        validators=[MinValueValidator(2000), MaxValueValidator(2999)],
        blank=True,
        null=True,
    )

    def __str__(self):
        return f"{self.first_name} {self.last_name} ({self.email})"

    def full_name(self):
        """Return string containing user full name."""
        return f"{self.first_name} {self.last_name}"

    def reviews(self):
        """Return user reviews sorted by creation date."""
        return self.review_set.annotate(
            sum_votes=models.functions.Coalesce(
                models.Sum("vote__value"), models.Value(0)
            ),
            user_vote=models.functions.Coalesce(
                models.Sum("vote__value", filter=models.Q(vote__user=self)),
                models.Value(0),
            ),
        ).order_by("-created")

    def schedules(self):
        """Return user schedules"""
        return self.schedule_set.all()


class Instructor(models.Model):
    """Instructor model.

    Belongs to many departments.
    Has many courses.
    Has many departments.
    """

    # Instructor first_name. Optional.
    first_name = models.CharField(max_length=255, blank=True)
    # Instructor last_name. Required.
    last_name = models.CharField(max_length=255)
    # Instructor full_name. Auto-populated.
    full_name = models.CharField(max_length=511, editable=False, blank=True)
    # Instructor email. Optional.
    email = models.EmailField(blank=True)
    # Instructor departments. Optional.
    departments = models.ManyToManyField(Department)
    # hidden professor. Required. Default visible.
    hidden = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.first_name} {self.last_name} ({self.email})"

    def _stats_for_course(self, course):
        """Stored ``CourseInstructorStats`` row for this (course, instructor), or None.

        Denormalized review aggregates (issue #982). A missing row means either no
        non-hidden reviews for the pair or the backfill hasn't run; callers fall
        back to live aggregation.
        """
        course_id = course.pk if hasattr(course, "pk") else course
        return CourseInstructorStats.objects.filter(
            course_id=course_id, instructor=self
        ).first()

    def _live_avg_for_course(self, course, review_field):
        """Live ``Avg`` of ``review_field`` for this (course, instructor) pair."""
        return Review.objects.filter(
            course=course, instructor=self, hidden=False
        ).aggregate(v=models.Avg(review_field))["v"]

    # this implementation is the same as average_rating in Course
    # except with an extra
    def average_rating_for_course(self, course):
        """Compute average rating for course.

        Rating is defined as the average of recommendability,
        instructor rating, and enjoyability. Reads the denormalized
        ``CourseInstructorStats`` row (issue #982) with a live fallback."""
        stats = self._stats_for_course(course)
        if stats is not None:
            return stats.average_rating()

        ratings = Review.objects.filter(
            course=course, instructor=self, hidden=False
        ).aggregate(
            models.Avg("recommendability"),
            models.Avg("instructor_rating"),
            models.Avg("enjoyability"),
        )

        recommendability = ratings.get("recommendability__avg")
        instructor_rating = ratings.get("instructor_rating__avg")
        enjoyability = ratings.get("enjoyability__avg")

        # Return None if one component is absent.
        if not recommendability or not instructor_rating or not enjoyability:
            return None

        return (recommendability + instructor_rating + enjoyability) / 3

    def average_difficulty_for_course(self, course):
        """Compute average difficulty score."""
        stats = self._stats_for_course(course)
        if stats is not None:
            return stats.average_difficulty
        return self._live_avg_for_course(course, "difficulty")

    def average_enjoyability_for_course(self, course):
        """Computer average enjoyability"""
        stats = self._stats_for_course(course)
        if stats is not None:
            return stats.average_enjoyability
        return self._live_avg_for_course(course, "enjoyability")

    def average_instructor_rating_for_course(self, course):
        """Computer average instructor rating"""
        stats = self._stats_for_course(course)
        if stats is not None:
            return stats.average_instructor_rating
        return self._live_avg_for_course(course, "instructor_rating")

    def average_recommendability_for_course(self, course):
        """Computer average recommendability"""
        stats = self._stats_for_course(course)
        if stats is not None:
            return stats.average_recommendability
        return self._live_avg_for_course(course, "recommendability")

    def average_hours_for_course(self, course):
        """Compute average hrs/wk."""
        stats = self._stats_for_course(course)
        if stats is not None:
            return stats.average_hours_per_week
        return self._live_avg_for_course(course, "hours_per_week")

    def average_reading_hours_for_course(self, course):
        """Compute average reading hrs/wk."""
        stats = self._stats_for_course(course)
        if stats is not None:
            return stats.average_amount_reading
        return self._live_avg_for_course(course, "amount_reading")

    def average_writing_hours_for_course(self, course):
        """Compute average writing hrs/wk."""
        stats = self._stats_for_course(course)
        if stats is not None:
            return stats.average_amount_writing
        return self._live_avg_for_course(course, "amount_writing")

    def average_group_hours_for_course(self, course):
        """Compute average group work hrs/wk."""
        stats = self._stats_for_course(course)
        if stats is not None:
            return stats.average_amount_group
        return self._live_avg_for_course(course, "amount_group")

    def average_other_hours_for_course(self, course):
        """Compute average other HW hrs/wk."""
        stats = self._stats_for_course(course)
        if stats is not None:
            return stats.average_amount_homework
        return self._live_avg_for_course(course, "amount_homework")

    def average_gpa_for_course(self, course):
        """Compute average GPA"""
        return CourseInstructorGrade.objects.filter(
            course=course, instructor=self
        ).aggregate(models.Avg("average"))["average__avg"]

    def taught_courses(self):
        """Returns all sections taught by Instructor."""
        # this method is very inefficient and doesn't actually do what the name
        # implies (collecting Sections instead of Courses); work in progress
        return Section.objects.filter(instructors=self)

    def average_rating(self):
        """Compute average rating for all this Instructor's Courses"""
        ratings = Review.objects.filter(instructor=self, hidden=False).aggregate(
            models.Avg("recommendability"),
            models.Avg("instructor_rating"),
            models.Avg("enjoyability"),
        )

        recommendability = ratings.get("recommendability__avg")
        instructor_rating = ratings.get("instructor_rating__avg")
        enjoyability = ratings.get("enjoyability__avg")

        # Return None if one component is absent.
        if not recommendability or not instructor_rating or not enjoyability:
            return None

        return (recommendability + instructor_rating + enjoyability) / 3

    def average_difficulty(self):
        """Compute average difficulty for all this Instructor's Courses"""
        return Review.objects.filter(instructor=self, hidden=False).aggregate(
            models.Avg("difficulty")
        )["difficulty__avg"]

    def average_gpa(self):
        """Compute average GPA for all this Instructor's Courses"""
        return CourseInstructorGrade.objects.filter(instructor=self).aggregate(
            models.Avg("average")
        )["average__avg"]

    def save(self, *args, **kwargs):
        self.full_name = f"{self.first_name} {self.last_name}".strip()
        super().save(*args, **kwargs)

    def get_course_summaries(self, latest_only: bool = True):
        """Return a summary of courses taught by this instructor.

        latest_only=True  → current semester only
        latest_only=False → last 5 years (catalog window)
        """
        latest_semester = Semester.latest()

        if latest_only:
            section_scope = Section.objects.filter(
                course=OuterRef("pk"), instructors=self, semester=latest_semester
            )
        else:
            section_scope = Section.objects.filter(
                course=OuterRef("pk"),
                instructors=self,
                semester__year__gte=timezone.now().year - CATALOG_YEAR_WINDOW,
            )

        taught_by_exists = Exists(section_scope)
        latest_semester_number_sq = Subquery(
            section_scope.order_by("-semester__number").values("semester__number")[:1]
        )
        is_current_exists = Exists(
            Section.objects.filter(
                course=OuterRef("pk"), instructors=self, semester=latest_semester
            )
        )

        return (
            Course.objects.filter(number__gte=1000)
            .annotate(taught_by=taught_by_exists)
            .filter(taught_by=True)
            .annotate(
                subdepartment_name=F("subdepartment__name"),
                mnemonic=F("subdepartment__mnemonic"),
                name=Concat(
                    F("subdepartment__mnemonic"),
                    Value(" "),
                    F("number"),
                    Value(" | "),
                    F("title"),
                    output_field=CharField(),
                ),
                # One aggregated expression for avg_rating across review rows
                avg_rating=Avg(
                    (
                        F("review__instructor_rating")
                        + F("review__enjoyability")
                        + F("review__recommendability")
                    )
                    / Value(3.0),
                    filter=Q(review__instructor=self, review__hidden=False),
                ),
                avg_difficulty=Avg(
                    "review__difficulty",
                    filter=Q(review__instructor=self, review__hidden=False),
                ),
                avg_gpa=Avg(
                    "courseinstructorgrade__average",
                    filter=Q(courseinstructorgrade__instructor=self),
                ),
                latest_semester_number=latest_semester_number_sq,
                is_current=is_current_exists,
            )
            .values(
                "id",
                "number",
                "title",
                "subdepartment_name",
                "mnemonic",
                "name",
                "avg_rating",
                "avg_difficulty",
                "avg_gpa",
                "latest_semester_number",
                "is_current",
            )
            .order_by("subdepartment_name", "name")
        )

    class Meta:
        indexes = [
            GinIndex(
                fields=["first_name"],
                opclasses=["gin_trgm_ops"],
                name="first_name_instructor",
            ),
            GinIndex(
                fields=["last_name"],
                opclasses=["gin_trgm_ops"],
                name="last_name_instructor",
            ),
            GinIndex(
                fields=["full_name"],
                opclasses=["gin_trgm_ops"],
                name="full_name_instructor",
            ),
        ]


class Semester(models.Model):
    """Semester model.

    Has many Sections.
    Can belong to many Courses.
    """

    # Enumeration of possible seasons.
    SEASONS = (
        ("FALL", "Fall"),
        ("JANUARY", "January"),
        ("SPRING", "Spring"),
        ("SUMMER", "Summer"),
    )

    # Semester year. Required.
    year = models.IntegerField(
        validators=[MinValueValidator(2000), MaxValueValidator(2999)]
    )
    # Semester season. Required.
    season = models.CharField(max_length=7, choices=SEASONS)

    """
    Semester number as defined by SIS and Lou's List. Required.

    e.g. Semester 1208

    1 - Always the first digit.
    20 - Year (2020).
    8 - First month of season (August, so Fall).

    Other examples:
    1191 - January 2019
    1182 - Spring 2018
    1166 - Summer 2016.
    """
    number = models.IntegerField(help_text="As defined in SIS/Lou's List", unique=True)

    def __repr__(self):
        return f"{self.year} {self.season.title()} ({self.number})"

    def __str__(self):
        return f"{self.season.title()} {self.year}"

    def is_after(self, other_sem):
        """Returns True if semester occurred later than other_semester."""
        return self.number > other_sem.number

    @staticmethod
    def latest():
        """Returns the latest semester."""
        return Semester.objects.order_by("-number").first()

    class Meta:
        indexes = [
            models.Index(fields=["year", "season"]),
            models.Index(fields=["number"]),
        ]

        constraints = [
            models.UniqueConstraint(fields=["season", "year"], name="unique semesters")
        ]


class Discipline(models.Model):
    """Discipline model.

    Has many Courses.
    """

    name = models.CharField(max_length=255, unique=True)

    def __str__(self):
        return self.name


class Course(models.Model):
    """Course model.

    Belongs to a Subdepartment.
    Has many Sections.
    Has a Semester last taught.
    """

    # Course title. Required.
    title = models.CharField(max_length=255)
    # Course description. Optional.
    description = models.TextField(blank=True)
    # Course disciplines. Optional.
    disciplines = models.ManyToManyField(Discipline, blank=True)

    # Course number. Required.
    number = models.IntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(99999)]
    )

    # Subdepartment foreign key. Required.
    subdepartment = models.ForeignKey(Subdepartment, on_delete=models.CASCADE)
    # Semester that the course was most recently taught.
    semester_last_taught = models.ForeignKey(Semester, on_delete=models.CASCADE)
    # Subdepartment mnemonic and course number. Required.
    combined_mnemonic_number = models.CharField(max_length=255, blank=True)

    def __str__(self):
        return f"{self.subdepartment.mnemonic} {self.number} | {self.title}"

    def save(self, *args, **kwargs):
        self.combined_mnemonic_number = (
            f"{self.subdepartment.mnemonic} {self.number}".strip()
        )
        super().save(*args, **kwargs)

    def compute_pre_req(self):
        """Returns course pre-requisite(s)."""
        return self.parse_course_description()[0]

    def course_description_without_pre_req(self):
        """Returns course description without its pre-requisite(s)."""
        return self.parse_course_description()[1]

    def parse_course_description(self):
        """Returns a tuple with pre-requisite(s)
        and course description without the pre-requisite(s)."""
        # When no pre-req
        course_description_without_pre_req = self.description
        pre_req = ""
        if "Prerequisite" in self.description:
            # Get pre_req from beginning to end
            from_pre_req_to_end = self.description[
                self.description.find("Prerequisite") :
            ]
            # Get rid of title of "Prerequisite"
            pre_req_no_title = from_pre_req_to_end[from_pre_req_to_end.find(":") + 1 :]

            # Check if in-line or not for pre_req
            if pre_req_no_title.find(".") > 0:
                pre_req = pre_req_no_title[: pre_req_no_title.find(".")]
            else:
                pre_req = pre_req_no_title

            # Check whether it is inline or at end for extracting course_description_without_pre_req
            if from_pre_req_to_end.find(".") > 0:
                course_description_without_pre_req = self.description.replace(
                    from_pre_req_to_end[: from_pre_req_to_end.find(".") + 1], ""
                )
            else:
                course_description_without_pre_req = self.description.replace(
                    from_pre_req_to_end, ""
                )

        return (pre_req, course_description_without_pre_req)

    def code(self):
        """Returns the courses code string."""
        return f"{self.subdepartment.mnemonic} {self.number}"

    def eval_link(self):
        """Returns link to student eval page for that class"""
        link = (
            f"https://evals.itc.virginia.edu/course-selectionguide/pages/SGMain.jsp?cmp="
            f"{self.subdepartment.mnemonic},{self.number}"
        )
        return link

    def is_recent(self):
        """Returns True if course was taught in current semester."""
        return self.semester_last_taught == Semester.latest()

    def _stats(self):
        """Return the stored ``CourseStats`` row for this course, or ``None``.

        Denormalized review aggregates (issue #982). Missing rows mean either the
        course has no non-hidden reviews or the backfill hasn't run yet; callers
        fall back to live aggregation in that case.

        Queries fresh each call rather than returning the cached ``self.stats``
        reverse relation: Django caches that related object on the instance, so a
        review change (which updates the row via signals) would otherwise stay
        invisible to a later read through the same ``Course`` instance.
        """
        return CourseStats.objects.filter(course=self).first()

    def _live_average_rating(self):
        """Aggregate composite rating directly from reviews (fallback path)."""
        ratings = Review.objects.filter(course=self, hidden=False).aggregate(
            models.Avg("recommendability"),
            models.Avg("instructor_rating"),
            models.Avg("enjoyability"),
        )

        recommendability = ratings.get("recommendability__avg")
        instructor_rating = ratings.get("instructor_rating__avg")
        enjoyability = ratings.get("enjoyability__avg")

        # Return None if one component is absent.
        if not recommendability or not instructor_rating or not enjoyability:
            return None

        return (recommendability + instructor_rating + enjoyability) / 3

    def average_rating(self):
        """Average rating (mean of recommendability, instructor rating, enjoyability).

        Reads the denormalized ``CourseStats`` row (issue #982); falls back to live
        aggregation when no stats row exists (e.g. before the backfill runs).
        """
        stats = self._stats()
        if stats is not None:
            return stats.average_rating()
        return self._live_average_rating()

    def average_difficulty(self):
        """Compute average difficulty score.

        Reads the denormalized ``CourseStats`` row (issue #982); falls back to live
        aggregation when no stats row exists.
        """
        stats = self._stats()
        if stats is not None:
            return stats.average_difficulty
        return Review.objects.filter(course=self, hidden=False).aggregate(
            models.Avg("difficulty")
        )["difficulty__avg"]

    def average_gpa(self):
        """Compute average GPA."""
        return CourseGrade.objects.filter(course=self).aggregate(models.Avg("average"))[
            "average__avg"
        ]

    def review_count(self):
        """Compute total number of course reviews."""
        return self.review_set.count()

    @classmethod
    def with_stats(cls):
        """Base queryset annotated with display stats (rating, difficulty, GPA, mnemonic).

        Rating/difficulty are read from the denormalized ``CourseStats`` table
        (issue #982) via the OneToOne ``stats`` relation, so browse/search no longer
        re-aggregate every ``Review`` per request. A ``Coalesce`` fallback to a live
        per-course review subquery keeps values correct for any course whose stats
        row is missing (e.g. before the backfill runs).

        GPA still uses a subquery over ``CourseGrade`` (grades are out of scope for
        #982) to avoid a cartesian product between the review and grade tables.
        """
        avg_gpa_sq = Subquery(
            CourseGrade.objects.filter(course=OuterRef("pk"))
            .values("course")
            .annotate(v=Avg("average"))
            .values("v")
        )
        # Live fallbacks, expressed as correlated subqueries so they don't force a
        # review JOIN on the outer query (only evaluated when the stored value is
        # NULL, i.e. no CourseStats row yet).
        live_rating_sq = Subquery(
            Review.objects.filter(course=OuterRef("pk"), hidden=False)
            .values("course")
            .annotate(
                v=Avg(
                    (F("instructor_rating") + F("enjoyability") + F("recommendability"))
                    / Value(3.0),
                    output_field=FloatField(),
                )
            )
            .values("v")
        )
        live_difficulty_sq = Subquery(
            Review.objects.filter(course=OuterRef("pk"), hidden=False)
            .values("course")
            .annotate(v=Avg("difficulty"))
            .values("v")
        )
        # Stored composite rating: mean of the three stored component averages.
        # NULL if any component is missing (matches average_rating() semantics).
        stored_rating = (
            F("stats__average_instructor_rating")
            + F("stats__average_enjoyability")
            + F("stats__average_recommendability")
        ) / Value(3.0)
        return cls.objects.select_related(
            "subdepartment", "semester_last_taught", "stats"
        ).annotate(
            mnemonic=F("subdepartment__mnemonic"),
            average_rating=Coalesce(
                stored_rating, live_rating_sq, output_field=FloatField()
            ),
            average_difficulty=Coalesce(
                F("stats__average_difficulty"),
                live_difficulty_sq,
                output_field=FloatField(),
            ),
            average_gpa=avg_gpa_sq,
        )

    def get_instructors_and_data(self, latest_semester, latest_only=True):
        """Annotate instructors with ratings, difficulty, GPA, and semester last taught.

        Uses FilteredRelation so the course condition moves into the JOIN ON clause
        rather than a FILTER aggregate clause.  This lets PostgreSQL use the
        (instructor_id, course_id) compound indexes on review and
        courseinstructorgrade directly, and eliminates the cartesian product
        between unrelated review and grade rows before GROUP BY.

        Args:
            latest_semester: The most recent semester
            latest_only: True → current semester only; False → last 5 years
        """
        if latest_only:
            base_filter = {
                "section__course": self,
                "section__semester": latest_semester,
            }
        else:
            base_filter = {
                "section__course": self,
                "section__semester__year__gte": timezone.now().year
                - CATALOG_YEAR_WINDOW,
            }

        semester_last_taught_number = (
            Value(latest_semester.number, output_field=IntegerField())
            if latest_only
            else Subquery(
                Section.objects.filter(course=self, instructors=OuterRef("pk"))
                .order_by("-semester__number")
                .values("semester__number")[:1]
            )
        )

        # Denormalized review stats for this (course, instructor) pair (issue #982).
        # Read stored rating/difficulty via correlated subqueries; Coalesce to a
        # live review aggregate so instructors without a stats row (e.g. before the
        # backfill runs) still show correct numbers.
        stats_base = CourseInstructorStats.objects.filter(
            course=self, instructor=OuterRef("pk")
        )
        stored_rating_sq = Subquery(
            stats_base.values(
                "average_instructor_rating",
                "average_enjoyability",
                "average_recommendability",
            ).values(
                v=(
                    F("average_instructor_rating")
                    + F("average_enjoyability")
                    + F("average_recommendability")
                )
                / Value(3.0)
            )[:1]
        )
        stored_difficulty_sq = Subquery(stats_base.values("average_difficulty")[:1])
        live_rating_sq = Subquery(
            Review.objects.filter(course=self, instructor=OuterRef("pk"), hidden=False)
            .values("instructor")
            .annotate(
                v=Avg(
                    (F("instructor_rating") + F("enjoyability") + F("recommendability"))
                    / Value(3.0)
                )
            )
            .values("v")
        )
        live_difficulty_sq = Subquery(
            Review.objects.filter(course=self, instructor=OuterRef("pk"), hidden=False)
            .values("instructor")
            .annotate(v=Avg("difficulty"))
            .values("v")
        )

        return (
            Instructor.objects.filter(hidden=False, **base_filter)
            .distinct()
            .annotate(
                course_grades=FilteredRelation(
                    "courseinstructorgrade",
                    condition=Q(courseinstructorgrade__course=self),
                ),
            )
            .annotate(
                rating=Coalesce(
                    stored_rating_sq, live_rating_sq, output_field=FloatField()
                ),
                gpa=Avg("course_grades__average"),
                difficulty=Coalesce(
                    stored_difficulty_sq,
                    live_difficulty_sq,
                    output_field=FloatField(),
                ),
                semester_last_taught_number=semester_last_taught_number,
            )
        )

    def sort_instructors_by_key(
        self,
        latest_semester: Semester,
        latest_only: bool,
        order: str,
        sortby: str,
    ):
        """Sort instructors by `sortby`, NULLs always last."""
        sort_field_map = {
            "gpa": "gpa",
            "rating": "rating",
            "difficulty": "difficulty",
            "last_taught": "semester_last_taught_number",
        }
        sort_field = sort_field_map.get(sortby, "semester_last_taught_number")
        order_expr = (
            F(sort_field).desc(nulls_last=True)
            if order == "desc"
            else F(sort_field).asc(nulls_last=True)
        )
        return self.get_instructors_and_data(latest_semester, latest_only).order_by(
            order_expr, "last_name", "first_name"
        )

    @classmethod
    def filter_by_time(cls, days=None, start_time=None, end_time=None):
        """Filter courses by available times."""
        query = cls.objects.all()

        # Get the latest semester
        current_semester = Semester.latest()

        section_conditions = Q(section__semester=current_semester)

        if days:
            # Get unavailable days
            unavailable_days = {
                SECTION_DAY_CODE_TO_SECTIONTIME_FIELD[d]
                for d in days
                if d in SECTION_DAY_CODE_TO_SECTIONTIME_FIELD
            }

            # Filter for sections that don't meet on unavailable days
            for day in unavailable_days:
                section_conditions &= Q(**{f"section__sectiontime__{day}": False})

        if start_time:
            section_conditions &= Q(section__sectiontime__start_time__gte=start_time)
        if end_time:
            section_conditions &= Q(section__sectiontime__end_time__lte=end_time)

        query = query.filter(section_conditions)
        return query.distinct()

    class Meta:
        indexes = [
            GinIndex(
                fields=["combined_mnemonic_number"],
                opclasses=["gin_trgm_ops"],
                name="course_mnemonic_number",
            ),
            GinIndex(
                fields=["title"],
                opclasses=["gin_trgm_ops"],
                name="title_gin_index",
            ),
        ]

        constraints = [
            models.UniqueConstraint(
                fields=["subdepartment", "number"],
                name="unique course subdepartment and number",
            )
        ]


class CourseGrade(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, null=True)
    average = models.FloatField(default=0.0, null=True)
    a_plus = models.IntegerField(default=0)
    a = models.IntegerField(default=0)
    a_minus = models.IntegerField(default=0)
    b_plus = models.IntegerField(default=0)
    b = models.IntegerField(default=0)
    b_minus = models.IntegerField(default=0)
    c_plus = models.IntegerField(default=0)
    c = models.IntegerField(default=0)
    c_minus = models.IntegerField(default=0)
    dfw = models.IntegerField(default=0)
    total_enrolled = models.IntegerField(default=0)

    def __str__(self):
        return (
            f"{self.course.subdepartment.mnemonic} {self.course.number} {self.average}"
        )

    class Meta:
        indexes = [
            models.Index(fields=["course"]),
        ]


class CourseInstructorGrade(models.Model):
    instructor = models.ForeignKey(Instructor, on_delete=models.CASCADE, null=True)
    course = models.ForeignKey(Course, on_delete=models.CASCADE, null=True)
    average = models.FloatField(default=0.0, null=True)
    a_plus = models.IntegerField(default=0)
    a = models.IntegerField(default=0)
    a_minus = models.IntegerField(default=0)
    b_plus = models.IntegerField(default=0)
    b = models.IntegerField(default=0)
    b_minus = models.IntegerField(default=0)
    c_plus = models.IntegerField(default=0)
    c = models.IntegerField(default=0)
    c_minus = models.IntegerField(default=0)
    dfw = models.IntegerField(default=0)
    total_enrolled = models.IntegerField(default=0)

    def __str__(self):
        return (
            f"{self.instructor.first_name} {self.instructor.last_name} "
            f"{self.course.subdepartment.mnemonic} {self.course.number} {self.average}"
        )

    class Meta:
        indexes = [
            models.Index(fields=["course", "instructor"]),
            models.Index(fields=["instructor", "course"]),
            models.Index(fields=["course"]),
            models.Index(fields=["instructor"]),
        ]


# Review fields whose averages are stored on the denormalized stats models below.
# Each entry maps a Review field name -> the stats-model column that holds its average.
# See issue #982: these aggregates used to be recomputed from every Review on each
# request; they are now maintained incrementally (recompute-from-scratch on each
# Review change) and read directly by the display/read paths.
REVIEW_STAT_FIELDS = {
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


class _BaseReviewStats(models.Model):
    """Shared denormalized review-average columns (issue #982).

    Stores the average of every Review field that display/read paths aggregate,
    plus ``review_count`` so an empty aggregate can be told apart from a genuine
    zero. Composite "rating" is intentionally NOT stored: it is derived from the
    three rating components via :meth:`average_rating` so there is a single source
    of truth. Only non-hidden reviews are counted.
    """

    review_count = models.PositiveIntegerField(default=0)
    average_instructor_rating = models.FloatField(null=True, blank=True)
    average_difficulty = models.FloatField(null=True, blank=True)
    average_recommendability = models.FloatField(null=True, blank=True)
    average_enjoyability = models.FloatField(null=True, blank=True)
    average_hours_per_week = models.FloatField(null=True, blank=True)
    average_amount_reading = models.FloatField(null=True, blank=True)
    average_amount_writing = models.FloatField(null=True, blank=True)
    average_amount_group = models.FloatField(null=True, blank=True)
    average_amount_homework = models.FloatField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

    def average_rating(self):
        """Composite rating = mean of the three rating components.

        Matches the historic ``Course.average_rating`` / ``Instructor`` logic:
        returns ``None`` unless all three components are present and non-zero.
        """
        recommendability = self.average_recommendability
        instructor_rating = self.average_instructor_rating
        enjoyability = self.average_enjoyability
        if not recommendability or not instructor_rating or not enjoyability:
            return None
        return (recommendability + instructor_rating + enjoyability) / 3


class CourseStats(_BaseReviewStats):
    """Course-level rollup of review averages across all instructors (issue #982)."""

    course = models.OneToOneField(
        Course, on_delete=models.CASCADE, related_name="stats"
    )

    def __str__(self):
        return f"Stats for {self.course} ({self.review_count} reviews)"


class CourseInstructorStats(_BaseReviewStats):
    """Per (course, instructor) rollup of review averages (issue #982)."""

    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="instructor_stats"
    )
    instructor = models.ForeignKey(
        Instructor, on_delete=models.CASCADE, related_name="course_stats"
    )

    def __str__(self):
        return (
            f"Stats for {self.course} / {self.instructor} ({self.review_count} reviews)"
        )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["course", "instructor"],
                name="unique_course_instructor_stats",
            )
        ]
        indexes = [
            models.Index(fields=["course", "instructor"]),
            models.Index(fields=["instructor", "course"]),
        ]


class CourseInstructorSemesterGrade(models.Model):
    semester = models.ForeignKey(Semester, on_delete=models.CASCADE, null=True)
    instructor = models.ForeignKey(Instructor, on_delete=models.CASCADE, null=True)
    course = models.ForeignKey(Course, on_delete=models.CASCADE, null=True)
    average = models.FloatField(default=0.0, null=True)
    a_plus = models.IntegerField(default=0)
    a = models.IntegerField(default=0)
    a_minus = models.IntegerField(default=0)
    b_plus = models.IntegerField(default=0)
    b = models.IntegerField(default=0)
    b_minus = models.IntegerField(default=0)
    c_plus = models.IntegerField(default=0)
    c = models.IntegerField(default=0)
    c_minus = models.IntegerField(default=0)
    dfw = models.IntegerField(default=0)
    total_enrolled = models.IntegerField(default=0)

    def __str__(self):
        return (
            f"{self.instructor.first_name} {self.instructor.last_name} "
            f"{self.course.subdepartment.mnemonic} {self.course.number} {self.average}"
            f" {self.semester.year} {self.semester.season}"
        )

    class Meta:
        indexes = [
            models.Index(fields=["course", "instructor", "semester"]),
        ]


class Section(models.Model):
    """Section model.

    Belongs to a Course.
    Has many Instructors.
    Has a Semester.
    """

    # Section number as listed on SIS/Lou's List. Required.
    sis_section_number = models.IntegerField()  # NOTE: not unique!
    # Section instructors. Optional.
    instructors = models.ManyToManyField(Instructor)

    # Section Semester foreign key. Required.
    semester = models.ForeignKey(Semester, on_delete=models.CASCADE)
    # Section Course foreign key. Required.
    course = models.ForeignKey(Course, on_delete=models.CASCADE)

    # Section topic. Optional. E.g. for CS 4501, each section has a
    # different topic.
    topic = models.TextField(blank=True)

    # Section cost. Optional. e.g. 'No Cost Course Materials' or 'Low Cost Course Materials'.
    cost = models.CharField(max_length=255, blank=True)

    # Section # of units. Optional.
    units = models.CharField(max_length=10, blank=True)
    # Parsed catalog credits (whole units; 0,0 if SIS text is missing or unparseable).
    units_min = models.IntegerField(default=0)
    units_max = models.IntegerField(default=0)
    # Section section_type. Optional. e.g. 'lec' or 'lab'.
    section_type = models.CharField(max_length=255, blank=True)

    # Comma-separated list of times the section is taught.
    section_times = models.CharField(max_length=255, blank=True)

    # Enrollment data fields
    # Total number of enrolled students. Optional.
    enrollment_taken = models.IntegerField(null=True, blank=True)
    # Maximum number of students allowed to enroll. Optional.
    enrollment_limit = models.IntegerField(null=True, blank=True)
    # Total number of students on the waitlist. Optional.
    waitlist_taken = models.IntegerField(null=True, blank=True)
    # Maximum number of students allowed on the waitlist. Optional.
    waitlist_limit = models.IntegerField(null=True, blank=True)

    def __str__(self):
        return (
            f"{self.course} | {self.semester} | "
            f"{', '.join(str(i) for i in self.instructors.all())}"
        )

    class Meta:
        indexes = [
            models.Index(fields=["semester", "course"]),
            models.Index(fields=["course"]),
        ]

        constraints = [
            models.UniqueConstraint(
                fields=["sis_section_number", "semester"],
                name="unique sections per semesters",
            )
        ]

    @property
    def is_variable_credit(self) -> bool:
        """True when the section allows a range of credit hours (min != max)."""
        return self.units_min < self.units_max


class SectionTime(models.Model):
    """Section meeting time model.

    Belongs to a Section.
    """

    section = models.ForeignKey("Section", on_delete=models.CASCADE)

    # Individual day fields
    monday = models.BooleanField(default=False)
    tuesday = models.BooleanField(default=False)
    wednesday = models.BooleanField(default=False)
    thursday = models.BooleanField(default=False)
    friday = models.BooleanField(default=False)

    start_time = models.TimeField()
    end_time = models.TimeField()

    def __str__(self):
        days = []
        if self.monday:
            days.append("MON")
        if self.tuesday:
            days.append("TUE")
        if self.wednesday:
            days.append("WED")
        if self.thursday:
            days.append("THU")
        if self.friday:
            days.append("FRI")
        return f"{','.join(days)} {self.start_time}-{self.end_time}"

    @property
    def days_list(self):
        """Return list of days this section meets."""
        days = []
        if self.monday:
            days.append("MON")
        if self.tuesday:
            days.append("TUE")
        if self.wednesday:
            days.append("WED")
        if self.thursday:
            days.append("THU")
        if self.friday:
            days.append("FRI")
        return days

    class Meta:
        indexes = [
            models.Index(fields=["monday"]),
            models.Index(fields=["tuesday"]),
            models.Index(fields=["wednesday"]),
            models.Index(fields=["thursday"]),
            models.Index(fields=["friday"]),
            models.Index(fields=["start_time"]),
            models.Index(fields=["end_time"]),
        ]


class Review(models.Model):
    """Review model.

    Belongs to a User.
    Has a Course.
    Has an Instructor.
    Has an Semester.
    Can optionally have a Club instead of a Course.
    """

    # Review text. Optional.
    text = models.TextField(blank=True)
    # Review user foreign key. Required.
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    # Review course foreign key. Required only if club is not provided.
    course = models.ForeignKey(Course, on_delete=models.CASCADE, null=True, blank=True)
    # Review club foreign key. Optional alternative to course.
    club = models.ForeignKey(Club, on_delete=models.CASCADE, null=True, blank=True)
    # Review instructor foreign key. Required only if club is not provided.
    instructor = models.ForeignKey(
        Instructor, on_delete=models.CASCADE, null=True, blank=True
    )
    # Review semester foreign key. Required.
    semester = models.ForeignKey(Semester, on_delete=models.CASCADE)
    # Email of reviewer for Review Drive, should be blank most of the time
    # Only done for reviews without accounts
    email = models.CharField(default="", null=True, blank=True)
    # Toxicity rating of review
    toxicity_rating = models.IntegerField(default=0)
    # Most relevant toxicity category, only exists if review has text
    toxicity_category = models.CharField(blank=True)

    # Enum of Rating options.
    RATINGS = (
        (1, 1),
        (2, 2),
        (3, 3),
        (4, 4),
        (5, 5),
    )
    # Review instructor rating. Required.
    instructor_rating = models.PositiveSmallIntegerField(choices=RATINGS)
    # Review difficulty. Required.
    difficulty = models.PositiveSmallIntegerField(choices=RATINGS)
    # Review recommendability. Required.
    recommendability = models.PositiveSmallIntegerField(choices=RATINGS)
    # Review enjoyability. Required.
    enjoyability = models.PositiveSmallIntegerField(choices=RATINGS)

    # Review hours per week. Required.
    # hours_per_week used to be the only thing, but we also brought back the
    # subcategories. This is just a sum, but I'm keeping it because other parts
    # of the codebase depend on this model field existing and I'm not fixing them.
    # TODO: make validators/tests to ensure hours_per_week is the sum, or just
    #  remove it entirely from the model and replace w/ function
    hours_per_week = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(80)]
    )
    # Review hours of reading per week. Required.
    amount_reading = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(20)]
    )
    # Review hours of writing per week. Required.
    amount_writing = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(20)]
    )
    # Review hours of group work per week. Required.
    amount_group = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(20)]
    )
    # Review hours of homework per week. Required.
    amount_homework = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(20)]
    )

    # Review created date. Required.
    created = models.DateTimeField(auto_now_add=True)
    # Review modified date. Required.
    modified = models.DateTimeField(auto_now=True)

    # Review visibility. Required. Default visible.
    hidden = models.BooleanField(default=False)

    # does this get used anywhere? not sure
    def average(self):
        """Average score for review."""
        return (self.instructor_rating + self.recommendability + self.enjoyability) / 3

    def count_votes(self):
        """Sum votes for review."""
        return self.vote_set.aggregate(
            upvotes=Coalesce(models.Sum("value", filter=models.Q(value=1)), 0),
            downvotes=Coalesce(Abs(models.Sum("value", filter=models.Q(value=-1))), 0),
        )

    def upvote(self, user):
        """Create an upvote."""

        # Check if already upvoted.
        upvoted = Vote.objects.filter(
            user=user,
            review=self,
            value=1,
        ).exists()

        # Delete all prior votes.
        Vote.objects.filter(
            user=user,
            review=self,
        ).delete()

        # Don't upvote again if previously upvoted.
        if upvoted:
            return

        Vote.objects.create(
            value=1,
            user=user,
            review=self,
        )

    def downvote(self, user):
        """Create a downvote."""

        # Check if already downvoted.
        downvoted = Vote.objects.filter(
            user=user,
            review=self,
            value=-1,
        ).exists()

        # Delete all prior votes.
        Vote.objects.filter(
            user=user,
            review=self,
        ).delete()

        # Don't downvote again if previously downvoted.
        if downvoted:
            return

        Vote.objects.create(
            value=-1,
            user=user,
            review=self,
        )

    @staticmethod
    def get_sorted_reviews(course_id, instructor_id, user, method="", semester=None):
        """Prepare review list for course-instructor page."""

        # Filter out reviews that are hidden, have no text, or are toxic.
        reviews = (
            Review.objects.filter(
                instructor=instructor_id,
                course=course_id,
                toxicity_rating__lt=settings.TOXICITY_THRESHOLD,
                hidden=False,
            )
            .exclude(text="")
            .annotate(
                sum_votes=models.functions.Coalesce(
                    models.Sum("vote__value"), models.Value(0)
                ),
            )
        )

        if semester is not None:
            reviews = reviews.filter(semester=semester)

        if user.is_authenticated:
            reviews = reviews.annotate(
                user_vote=models.functions.Coalesce(
                    models.Sum("vote__value", filter=models.Q(vote__user=user)),
                    models.Value(0),
                ),
            )

        return Review.sort(reviews, method)

    @staticmethod
    def _annotate_average(reviews):
        """Annotate reviews with the average of the three rating fields."""
        return reviews.annotate(
            average=ExpressionWrapper(
                (F("instructor_rating") + F("recommendability") + F("enjoyability"))
                / 3,
                output_field=fields.FloatField(),
            )
        )

    @staticmethod
    def sort(reviews: "QuerySet[Review]", method="") -> "QuerySet[Review]":
        """Sort reviews by given method - upvotes, rating (low or high), or recent."""
        match method:
            case "Most Helpful":  # net votes
                return reviews.annotate(
                    upvotes=Coalesce(Sum("vote__value", filter=Q(vote__value=1)), 0),
                    downvotes=Coalesce(
                        Abs(Sum("vote__value", filter=Q(vote__value=-1))), 0
                    ),
                    helpful_score=ExpressionWrapper(
                        F("upvotes") - F("downvotes"),
                        output_field=fields.IntegerField(),
                    ),
                ).order_by("-helpful_score")
            case "Highest Rating":
                return Review._annotate_average(reviews).order_by("-average")
            case "Lowest Rating":
                return Review._annotate_average(reviews).order_by("average")
            case "Most Recent":
                return reviews.order_by("-created")
            case "Default" | _:
                return reviews.order_by("-created")

    @staticmethod
    def get_paginated_reviews(
        course_id, instructor_id, user, page_number=1, method="", semester=None
    ) -> "Page[Review]":
        """Generate sorted, paginated reviews"""
        reviews = Review.get_sorted_reviews(
            course_id, instructor_id, user, method, semester
        )
        return paginate(reviews, page_number)

    def __str__(self):
        return f"Review by {self.user} for {self.course} taught by {self.instructor}"

    class Meta:
        # Improve scanning of reviews by course and instructor.
        indexes = [
            models.Index(fields=["course", "instructor"]),
            models.Index(fields=["user", "-created"]),
            models.Index(fields=["instructor", "course"]),
            models.Index(fields=["instructor"]),
            models.Index(fields=["user", "course"]),
        ]

        # Some of the tCF 1.0 data did not honor this constraint.
        # Should we add it and remove duplicates from old data?
        # - Sounds good, just keep the newer review - Jennifer

    #     constraints = [
    #         models.UniqueConstraint(
    #             fields=['user', 'course', 'instructor'],
    #             name='unique review per user, course, and instructor',
    #         )
    #     ]


class Vote(models.Model):
    """Vote model.

    Belongs to a User.
    Has a review.
    """

    # Vote value. Required.
    value = models.IntegerField(
        validators=[MinValueValidator(-1), MaxValueValidator(1)]
    )
    # Vote user foreign key. Required.
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    # Vote review foreign key. Required.
    review = models.ForeignKey(Review, on_delete=models.CASCADE)

    def __str__(self):
        return f"Vote of value {self.value} for {self.review} by {self.user}"

    class Meta:
        indexes = [
            models.Index(fields=["review"]),
        ]

        constraints = [
            models.UniqueConstraint(
                fields=["user", "review"],
                name="unique vote per user and review",
            )
        ]


class ReviewLLMSummary(models.Model):
    """AI-generated summary of reviews for a course-instructor pair."""

    course = models.ForeignKey(Course, on_delete=models.CASCADE)
    instructor = models.ForeignKey(Instructor, on_delete=models.CASCADE)
    summary_text = models.TextField()
    model_id = models.CharField(max_length=255)
    source_review_count = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Summary for {self.course} / {self.instructor}"

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["course", "instructor"],
                name="unique_course_instructor_summary",
            )
        ]


class Question(models.Model):
    """Question model.
    Belongs to a User.
    Has a course and instructor.
    """

    text = models.TextField()
    course = models.ForeignKey(Course, on_delete=models.CASCADE)
    instructor = models.ForeignKey(Instructor, on_delete=models.CASCADE, default=None)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    created = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Question for {self.course}"

    def count_votes(self):
        """Sum votes for review."""
        return self.votequestion_set.aggregate(
            upvotes=Coalesce(models.Sum("value", filter=models.Q(value=1)), 0),
            downvotes=Coalesce(Abs(models.Sum("value", filter=models.Q(value=-1))), 0),
        )

    def upvote(self, user):
        """Create an upvote."""

        # Check if already upvoted.
        upvoted = VoteQuestion.objects.filter(
            user=user,
            question=self,
            value=1,
        ).exists()

        # Delete all prior votes.
        VoteQuestion.objects.filter(
            user=user,
            question=self,
        ).delete()

        # Don't upvote again if previously upvoted.
        if upvoted:
            return

        VoteQuestion.objects.create(
            value=1,
            user=user,
            question=self,
        )

    def downvote(self, user):
        """Create a downvote."""

        # Check if already downvoted.
        downvoted = VoteQuestion.objects.filter(
            user=user,
            question=self,
            value=-1,
        ).exists()

        # Delete all prior votes.
        VoteQuestion.objects.filter(
            user=user,
            question=self,
        ).delete()

        # Don't downvote again if previously downvoted.
        if downvoted:
            return

        VoteQuestion.objects.create(
            value=-1,
            user=user,
            question=self,
        )

    @staticmethod
    def display_activity(course_id, instructor_id, user):
        """Prepare review list for course-instructor page."""
        question = (
            Question.objects.filter(instructor=instructor_id, course=course_id)
            .exclude(text="")
            .annotate(
                sum_q_votes=models.functions.Coalesce(
                    models.Sum("votequestion__value"), models.Value(0)
                ),
            )
        )
        if user.is_authenticated:
            question = question.annotate(
                user_q_vote=models.functions.Coalesce(
                    models.Sum(
                        "votequestion__value",
                        filter=models.Q(votequestion__user=user),
                    ),
                    models.Value(0),
                ),
            )
        return question.order_by("-created")


class Answer(models.Model):
    """Answer model.
    Belongs to a User.
    Has a question.
    """

    text = models.TextField()
    question = models.ForeignKey(Question, on_delete=models.CASCADE)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    created = models.DateTimeField(auto_now_add=True)
    semester = models.ForeignKey(Semester, on_delete=models.CASCADE, default=None)

    def __str__(self):
        return f"Answer for {self.question}"

    def count_votes(self):
        """Sum votes for answers."""
        return self.voteanswer_set.aggregate(
            upvotes=Coalesce(models.Sum("value", filter=models.Q(value=1)), 0),
            downvotes=Coalesce(Abs(models.Sum("value", filter=models.Q(value=-1))), 0),
        )

    def upvote(self, user):
        """Create an upvote."""

        # Check if already upvoted.
        upvoted = VoteAnswer.objects.filter(
            user=user,
            answer=self,
            value=1,
        ).exists()

        # Delete all prior votes.
        VoteAnswer.objects.filter(
            user=user,
            answer=self,
        ).delete()

        # Don't upvote again if previously upvoted.
        if upvoted:
            return

        VoteAnswer.objects.create(
            value=1,
            user=user,
            answer=self,
        )

    def downvote(self, user):
        """Create a downvote."""

        # Check if already downvoted.
        downvoted = VoteAnswer.objects.filter(
            user=user,
            answer=self,
            value=-1,
        ).exists()

        # Delete all prior votes.
        VoteAnswer.objects.filter(
            user=user,
            answer=self,
        ).delete()

        # Don't downvote again if previously downvoted.
        if downvoted:
            return

        VoteAnswer.objects.create(
            value=-1,
            user=user,
            answer=self,
        )

    @staticmethod
    def display_activity(question_id, user):
        """Prepare answers for course-instructor page."""
        answer = (
            Answer.objects.filter(question=question_id)
            .exclude(text="")
            .annotate(
                sum_a_votes=models.functions.Coalesce(
                    models.Sum("voteanswer__value"), models.Value(0)
                ),
            )
        )
        if user.is_authenticated:
            answer = answer.annotate(
                user_a_vote=models.functions.Coalesce(
                    models.Sum(
                        "voteanswer__value",
                        filter=models.Q(voteanswer__user=user),
                    ),
                    models.Value(0),
                ),
            )
        return answer.order_by("-created")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "question"],
                name="unique answer per user and question",
            )
        ]


class VoteQuestion(models.Model):
    """Vote model.

    Belongs to a User.
    Has a question.
    """

    # Vote value. Required.
    value = models.IntegerField(
        validators=[MinValueValidator(-1), MaxValueValidator(1)]
    )
    # Vote user foreign key. Required.
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    # Vote question foreign key. Required.
    question = models.ForeignKey(Question, on_delete=models.CASCADE)

    def __str__(self):
        return f"Vote of value {self.value} for {self.question} by {self.user}"

    class Meta:
        indexes = [
            models.Index(fields=["question"]),
        ]

        constraints = [
            models.UniqueConstraint(
                fields=["user", "question"],
                name="unique vote per user and question",
            )
        ]


class VoteAnswer(models.Model):
    """Vote model.

    Belongs to a User.
    Has a question.
    """

    # Vote value. Required.
    value = models.IntegerField(
        validators=[MinValueValidator(-1), MaxValueValidator(1)]
    )
    # Vote user foreign key. Required.
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    # Vote answer foreign key. Required.
    answer = models.ForeignKey(Answer, on_delete=models.CASCADE)

    def __str__(self):
        return f"Vote of value {self.value} for {self.answer} by {self.user}"

    class Meta:
        indexes = [
            models.Index(fields=["answer"]),
        ]

        constraints = [
            models.UniqueConstraint(
                fields=["user", "answer"],
                name="unique vote per user and answer",
            )
        ]


class Schedule(models.Model):
    """Schedule Model.

    Belongs to a user and a semester.
    Has a name.

    """

    name = models.CharField(max_length=255)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    semester = models.ForeignKey(Semester, on_delete=models.CASCADE)
    share_token = models.UUIDField(null=True, blank=True, unique=True, db_index=True)

    def __str__(self):
        return self.name

    class Meta:
        indexes = [
            models.Index(fields=["user", "semester"]),
        ]

    def get_schedule(self):
        """Get the schedule and all its related information"""
        # NOTE: there may be a way to combine all of these methods into
        #       one query, but it would be very complicated

        total_grade_points = 0
        total_course_credits = 0
        courses = self.get_scheduled_courses()

        # Heterogeneous aggregate: courses, units, ratings, difficulty, GPA.
        ret: list[Any] = [0] * 5
        ret[0] = courses  # list of courses in the schedule
        ret[1] = sum(c.enrolled_units for c in ret[0])
        ret[2] = (
            self.average_rating_for_schedule()
        )  # average rating for the courses in this schedule
        ret[3] = (
            self.average_schedule_difficulty()
        )  # average difficulty for the courses in this schedule

        # calculate weighted gpa based on credits
        for course in courses:
            course_gpa = course.gpa
            course_credits = float(course.enrolled_units)

            if not course_gpa:
                continue  # pass a given course if there is no gpa for it
            total_grade_points += course_gpa * course_credits
            total_course_credits += course_credits

        if total_course_credits:
            ret[4] = total_grade_points / total_course_credits
        else:
            ret[4] = 0.0
        return ret

    def get_scheduled_courses(self):
        """
        Return scheduled courses associated with this schedule,
        including details about the section and instructor.
        """

        queryset = (
            self.scheduledcourse_set.select_related("section", "instructor")
            .annotate(
                avg_recommendability=Coalesce(
                    models.Avg(
                        "section__course__review__recommendability",
                        filter=models.Q(
                            section__course__review__instructor=models.F("instructor")
                        ),
                    ),
                    models.Value(0.0),
                ),
                avg_instructor_rating=Coalesce(
                    models.Avg(
                        "section__course__review__instructor_rating",
                        filter=models.Q(
                            section__course__review__instructor=models.F("instructor")
                        ),
                    ),
                    models.Value(0.0),
                ),
                avg_enjoyability=Coalesce(
                    models.Avg(
                        "section__course__review__enjoyability",
                        filter=models.Q(
                            section__course__review__instructor=models.F("instructor")
                        ),
                    ),
                    models.Value(0.0),
                ),
                difficulty=Coalesce(
                    models.Avg(
                        "section__course__review__difficulty",
                        filter=models.Q(
                            section__course__review__instructor_id=models.F(
                                "instructor"
                            )
                        ),
                    ),
                    models.Value(0.0),
                ),
                title=Concat(
                    models.F("section__course__subdepartment__mnemonic"),
                    models.Value(" "),
                    models.F("section__course__number"),
                    output_field=models.CharField(),
                ),
            )
            .annotate(
                total_rating=models.ExpressionWrapper(
                    (
                        models.F("avg_recommendability")
                        + models.F("avg_instructor_rating")
                        + models.F("avg_enjoyability")
                    )
                    / models.Value(3),
                    output_field=models.FloatField(),
                )
            )
        )

        # Convert queryset to list to allow modifying each instance
        scheduled_courses = list(queryset)

        for scheduled_course in scheduled_courses:
            # Use the average_gpa_for_course method to get the GPA
            gpa = scheduled_course.instructor.average_gpa_for_course(
                scheduled_course.section.course
            )
            # Store the GPA in an attribute of the ScheduledCourse instance
            scheduled_course.gpa = gpa
            scheduled_course.credits = scheduled_course.enrolled_units

        return scheduled_courses

    def calculate_total_rating(self, rating):
        """Calculate the average rating across all categories"""
        total, count = 0, 0
        if rating["avg_recommendability"] is not None:
            total += rating["avg_recommendability"]
            count += 1
        if rating["avg_instructor_rating"] is not None:
            total += rating["avg_instructor_rating"]
            count += 1
        if rating["avg_enjoyability"] is not None:
            total += rating["avg_enjoyability"]
            count += 1
        return total / count if count > 0 else None

    def average_rating_for_schedule(self):
        """Compute average rating for all courses in a schedule.

        Rating is defined as the average of recommendability,
        instructor rating, and enjoyability."""
        # Aggregate average ratings for each instructor-section pair
        aggregated_ratings = (
            ScheduledCourse.objects.filter(schedule=self)
            .annotate(
                related_course_id=models.F("section__course_id"),
                related_instructor_id=models.F("instructor_id"),
                related_section_id=models.F("section_id"),
            )
            .values("related_course_id", "related_instructor_id", "related_section_id")
            .annotate(
                avg_recommendability=models.Avg(
                    "section__course__review__recommendability",
                    filter=models.Q(
                        section__course__review__instructor=models.F(
                            "related_instructor_id"
                        )
                    ),
                ),
                avg_instructor_rating=models.Avg(
                    "section__course__review__instructor_rating",
                    filter=models.Q(
                        section__course__review__instructor=models.F(
                            "related_instructor_id"
                        )
                    ),
                ),
                avg_enjoyability=models.Avg(
                    "section__course__review__enjoyability",
                    filter=models.Q(
                        section__course__review__instructor=models.F(
                            "related_instructor_id"
                        )
                    ),
                ),
            )
        )

        # Compute the overall average across all instructor-section pairs
        total_ratings = 0
        count = 0

        for rating in aggregated_ratings:
            if all(
                key in rating
                for key in [
                    "avg_recommendability",
                    "avg_instructor_rating",
                    "avg_enjoyability",
                ]
            ):
                summed_ratings = self.calculate_total_rating(rating)
                # if summed_ratings is zero, just continue
                # in order to provide better UX, could return some indication that courses
                # were skipped in the calculation
                if not summed_ratings:
                    continue
                total_ratings += summed_ratings
                count += 1  # Since we're summing three ratings for each course

        return total_ratings / count if count > 0 else 0.00

    def average_schedule_difficulty(self):
        """Compute average difficulty score."""

        result = (
            ScheduledCourse.objects.filter(schedule=self)
            .annotate(
                course_id=models.F("section__course_id"),  # Reference to the course
                related_instructor_id=models.F(
                    "instructor_id"
                ),  # Reference to the instructor
            )
            .values("course_id", "related_instructor_id")
            .annotate(
                avg_difficulty=models.Avg(
                    "section__course__review__difficulty",
                    filter=models.Q(
                        section__course__review__instructor_id=models.F(
                            "related_instructor_id"
                        )
                    ),
                )
            )
            .aggregate(overall_avg_difficulty=models.Avg("avg_difficulty"))
        )
        final_result = result.get("overall_avg_difficulty")
        return final_result if final_result else 0.00

    def average_schedule_gpa(self):
        """Compute the average GPA for this schedule"""

        average_gpa = CourseInstructorGrade.objects.filter(
            course__in=ScheduledCourse.objects.values_list(
                "section__course", flat=True
            ),
            instructor__in=ScheduledCourse.objects.values_list("instructor", flat=True),
        ).aggregate(models.Avg("average"))["average__avg"]
        return average_gpa


class ScheduleBookmark(models.Model):
    """Another user's shared schedule saved in the viewer's /schedule sidebar."""

    viewer = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="schedule_bookmarks"
    )
    schedule = models.ForeignKey(
        Schedule, on_delete=models.CASCADE, related_name="viewer_bookmarks"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["viewer", "schedule"],
                name="tcf_schedulebookmark_viewer_schedule_uniq",
            )
        ]
        indexes = [
            models.Index(fields=["viewer", "schedule"]),
        ]

    def __str__(self):
        return f"{self.viewer_id} bookmarks {self.schedule_id}"


class ScheduledCourse(models.Model):
    """ScheduledCourse Model.

    Belongs to a schedule and a course section.
    Has a time and instructor.

    """

    # Schedule model foreign key. Required.
    schedule = models.ForeignKey(Schedule, on_delete=models.CASCADE)
    # Section model foreign key. Required.
    section = models.ForeignKey(Section, on_delete=models.CASCADE)
    # Instructor for the section. Required.
    instructor = models.ForeignKey(Instructor, on_delete=models.CASCADE)
    # Time of the section. Required.
    time = models.CharField(max_length=255)
    # Credits the student is taking for this section (always set; equals units_min when fixed).
    enrolled_units = models.IntegerField(default=0)

    def __str__(self):
        return f"{self.section.course} | {self.instructor}"
