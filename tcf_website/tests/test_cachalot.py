from django.core.cache import cache
from django.test import TestCase

from ..models import School


class CachalotInvalidationTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.tracked = ["Architecture", "Batten", "Engineering", "Nursing"]
        self.school = School.objects.create(name="Engineering")

    def names(self):
        return list(
            School.objects.filter(name__in=self.tracked)
            .order_by("name")
            .values_list("name", flat=True)
        )

    def test_repeated_query_is_served_from_cache(self):
        self.assertEqual(self.names(), ["Engineering"])
        with self.assertNumQueries(0):
            self.assertEqual(self.names(), ["Engineering"])

    def test_save_invalidates_cached_query(self):
        self.assertEqual(self.names(), ["Engineering"])
        self.school.name = "Architecture"
        self.school.save()
        self.assertEqual(self.names(), ["Architecture"])

    def test_queryset_update_invalidates_cached_query(self):
        self.assertEqual(self.names(), ["Engineering"])
        School.objects.filter(pk=self.school.pk).update(name="Nursing")
        self.assertEqual(self.names(), ["Nursing"])

    def test_create_and_delete_invalidate_cached_query(self):
        self.assertEqual(self.names(), ["Engineering"])
        School.objects.create(name="Batten")
        self.assertEqual(self.names(), ["Batten", "Engineering"])
        self.school.delete()
        self.assertEqual(self.names(), ["Batten"])
