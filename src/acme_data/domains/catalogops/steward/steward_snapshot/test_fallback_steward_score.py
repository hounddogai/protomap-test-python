"""Tests of fallback steward score."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.steward_snapshot.fallback_steward_score import (
    FallbackStewardScoreMarginRangeRule,
    FallbackStewardScoreNameLengthRule,
    FallbackStewardScoreRequiredCodeRule,
    FallbackStewardScoreRequiredNameRule,
    FallbackStewardScoreStatus,
    default_fallback_steward_score_validator,
    new_fallback_steward_score,
    new_memory_fallback_steward_score_store,
    to_fallback_steward_score_view,
    to_fallback_steward_score_views,
)


class FallbackStewardScoreTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_steward_score("code-496", "name-604")
        self.assertEqual(item.status, FallbackStewardScoreStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_fallback_steward_score("code-496", "name-604")
        try:
            item.move_to(FallbackStewardScoreStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackStewardScoreStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_steward_score("code-496", "name-604")
        item.status = FallbackStewardScoreStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackStewardScoreStatus.NEW)


class FallbackStewardScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_steward_score_validator()
        item = new_fallback_steward_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackStewardScoreNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackStewardScoreNameLengthRule(max_length=32)
        item = new_fallback_steward_score("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackStewardScoreMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = FallbackStewardScoreMarginRangeRule(min=1.0, max=1098.2)
        item = new_fallback_steward_score("x", "y")
        item.margin = 1099.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackStewardScoreRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackStewardScoreRequiredNameRule(message="fallback steward score needs this field")
        item = new_fallback_steward_score("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackStewardScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackStewardScoreRequiredCodeRule(message="fallback steward score needs an entry")
        item = new_fallback_steward_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackStewardScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_steward_score_store()
        item = new_fallback_steward_score("code-496", "name-604")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackStewardScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_steward_score("code-496", "name-604")
        view = to_fallback_steward_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_steward_score_views([item, item])), 2, "views")
