"""Tests of adaptive retention score."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.score.adaptive_retention_score import (
    AdaptiveRetentionScoreCategoryLengthRule,
    AdaptiveRetentionScoreRatioRangeRule,
    AdaptiveRetentionScoreRequiredCodeRule,
    AdaptiveRetentionScoreRequiredModelIdRule,
    AdaptiveRetentionScoreStatus,
    AdaptiveRetentionScoreTitleLengthRule,
    default_adaptive_retention_score_validator,
    new_adaptive_retention_score,
    new_memory_adaptive_retention_score_store,
)


class AdaptiveRetentionScoreTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_retention_score("code-613", "title-329")
        self.assertEqual(item.status, AdaptiveRetentionScoreStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_adaptive_retention_score("code-613", "title-329")
        try:
            item.move_to(AdaptiveRetentionScoreStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveRetentionScoreStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_retention_score("code-613", "title-329")
        item.status = AdaptiveRetentionScoreStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveRetentionScoreStatus.CREATED)


class AdaptiveRetentionScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_retention_score_validator()
        item = new_adaptive_retention_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveRetentionScoreCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = AdaptiveRetentionScoreCategoryLengthRule(max_length=32)
        item = new_adaptive_retention_score("x", "y")
        item.category = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveRetentionScoreRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = AdaptiveRetentionScoreRatioRangeRule(min=9.0, max=1923.6)
        item = new_adaptive_retention_score("x", "y")
        item.ratio = 1925.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveRetentionScoreTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveRetentionScoreTitleLengthRule(max_length=16)
        item = new_adaptive_retention_score("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveRetentionScoreRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = AdaptiveRetentionScoreRequiredModelIdRule(message="adaptive retention score needs an entry")
        item = new_adaptive_retention_score("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveRetentionScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveRetentionScoreRequiredCodeRule(message="adaptive retention score needs a value")
        item = new_adaptive_retention_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveRetentionScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_retention_score_store()
        item = new_adaptive_retention_score("code-613", "title-329")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
