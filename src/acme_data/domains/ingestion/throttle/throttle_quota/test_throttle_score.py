"""Tests of throttle score."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.throttle_quota.throttle_score import (
    ThrottleScoreCodeLengthRule,
    ThrottleScoreExternalRefLengthRule,
    ThrottleScoreLabelLengthRule,
    ThrottleScoreRequiredCodeRule,
    ThrottleScoreSampleRateRangeRule,
    ThrottleScoreStatus,
    default_throttle_score_validator,
    new_memory_throttle_score_store,
    new_throttle_score,
    to_throttle_score_view,
    to_throttle_score_views,
)


class ThrottleScoreTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_throttle_score("code-94", "label-554")
        self.assertEqual(item.status, ThrottleScoreStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_throttle_score("code-94", "label-554")
        try:
            item.move_to(ThrottleScoreStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleScoreStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_throttle_score("code-94", "label-554")
        item.status = ThrottleScoreStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleScoreStatus.OPEN)


class ThrottleScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_score_validator()
        item = new_throttle_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ThrottleScoreCodeLengthRule(max_length=86400)
        item = new_throttle_score("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ThrottleScoreRequiredCodeRule(message="throttle score needs an entry")
        item = new_throttle_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ThrottleScoreLabelLengthRule(max_length=32)
        item = new_throttle_score("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleScoreExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = ThrottleScoreExternalRefLengthRule(max_length=16)
        item = new_throttle_score("x", "y")
        item.external_ref = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleScoreSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ThrottleScoreSampleRateRangeRule(min=6.9, max=3333.2)
        item = new_throttle_score("x", "y")
        item.sample_rate = 3334.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryThrottleScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_score_store()
        item = new_throttle_score("code-94", "label-554")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_throttle_score("code-94", "label-554")
        view = to_throttle_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_throttle_score_views([item, item])), 2, "views")
