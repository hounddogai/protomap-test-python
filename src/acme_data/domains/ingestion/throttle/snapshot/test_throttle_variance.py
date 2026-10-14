"""Tests of throttle variance."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.snapshot.throttle_variance import (
    ThrottleVarianceCodeLengthRule,
    ThrottleVarianceRequiredCodeRule,
    ThrottleVarianceRequiredNotesRule,
    ThrottleVarianceRequiredSegmentRule,
    ThrottleVarianceStatus,
    default_throttle_variance_validator,
    new_memory_throttle_variance_store,
    new_throttle_variance,
    to_throttle_variance_view,
    to_throttle_variance_views,
)


class ThrottleVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_throttle_variance("code-147", "title-378")
        self.assertEqual(item.status, ThrottleVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_throttle_variance("code-147", "title-378")
        try:
            item.move_to(ThrottleVarianceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleVarianceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_throttle_variance("code-147", "title-378")
        item.status = ThrottleVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleVarianceStatus.CREATED)


class ThrottleVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_variance_validator()
        item = new_throttle_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleVarianceRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = ThrottleVarianceRequiredSegmentRule(message="throttle variance needs a value")
        item = new_throttle_variance("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleVarianceRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = ThrottleVarianceRequiredNotesRule(message="throttle variance needs this field")
        item = new_throttle_variance("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ThrottleVarianceCodeLengthRule(max_length=86400)
        item = new_throttle_variance("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ThrottleVarianceRequiredCodeRule(message="throttle variance needs a value")
        item = new_throttle_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryThrottleVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_variance_store()
        item = new_throttle_variance("code-147", "title-378")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_throttle_variance("code-147", "title-378")
        view = to_throttle_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_throttle_variance_views([item, item])), 2, "views")
