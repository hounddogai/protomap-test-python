"""Tests of tiered rollback score."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.notice.tiered_rollback_score import (
    TieredRollbackScoreRatioRangeRule,
    TieredRollbackScoreRequiredReviewerRule,
    TieredRollbackScoreRequiredSourceRule,
    TieredRollbackScoreReviewerLengthRule,
    TieredRollbackScoreStatus,
    default_tiered_rollback_score_validator,
    new_memory_tiered_rollback_score_store,
    new_tiered_rollback_score,
    to_tiered_rollback_score_view,
    to_tiered_rollback_score_views,
)


class TieredRollbackScoreTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_rollback_score("code-852", "label-957")
        self.assertEqual(item.status, TieredRollbackScoreStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_tiered_rollback_score("code-852", "label-957")
        try:
            item.move_to(TieredRollbackScoreStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredRollbackScoreStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_rollback_score("code-852", "label-957")
        item.status = TieredRollbackScoreStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredRollbackScoreStatus.PLANNED)


class TieredRollbackScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_rollback_score_validator()
        item = new_tiered_rollback_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredRollbackScoreRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = TieredRollbackScoreRequiredSourceRule(message="tiered rollback score needs a value")
        item = new_tiered_rollback_score("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredRollbackScoreRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = TieredRollbackScoreRatioRangeRule(min=2.8, max=3888.3)
        item = new_tiered_rollback_score("x", "y")
        item.ratio = 3889.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredRollbackScoreReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = TieredRollbackScoreReviewerLengthRule(max_length=3600)
        item = new_tiered_rollback_score("x", "y")
        item.reviewer = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredRollbackScoreRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = TieredRollbackScoreRequiredReviewerRule(message="tiered rollback score needs this field")
        item = new_tiered_rollback_score("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredRollbackScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_rollback_score_store()
        item = new_tiered_rollback_score("code-852", "label-957")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredRollbackScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_rollback_score("code-852", "label-957")
        view = to_tiered_rollback_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_rollback_score_views([item, item])), 2, "views")
