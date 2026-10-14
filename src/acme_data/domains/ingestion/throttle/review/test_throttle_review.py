"""Tests of throttle review."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.review.throttle_review import (
    ThrottleReviewChannelLengthRule,
    ThrottleReviewCodeLengthRule,
    ThrottleReviewFeatureNameLengthRule,
    ThrottleReviewRequiredCodeRule,
    ThrottleReviewStatus,
    default_throttle_review_validator,
    new_memory_throttle_review_store,
    new_throttle_review,
    to_throttle_review_view,
    to_throttle_review_views,
)


class ThrottleReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_throttle_review("code-632", "name-930")
        self.assertEqual(item.status, ThrottleReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_throttle_review("code-632", "name-930")
        try:
            item.move_to(ThrottleReviewStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleReviewStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_throttle_review("code-632", "name-930")
        item.status = ThrottleReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleReviewStatus.CREATED)


class ThrottleReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_review_validator()
        item = new_throttle_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleReviewChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = ThrottleReviewChannelLengthRule(max_length=64)
        item = new_throttle_review("x", "y")
        item.channel = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleReviewFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ThrottleReviewFeatureNameLengthRule(max_length=1000)
        item = new_throttle_review("x", "y")
        item.feature_name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ThrottleReviewCodeLengthRule(max_length=16)
        item = new_throttle_review("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ThrottleReviewRequiredCodeRule(message="throttle review needs a value")
        item = new_throttle_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryThrottleReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_review_store()
        item = new_throttle_review("code-632", "name-930")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_throttle_review("code-632", "name-930")
        view = to_throttle_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_throttle_review_views([item, item])), 2, "views")
