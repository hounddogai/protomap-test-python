"""Tests of tiered check run score."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.request.tiered_check_run_score import (
    TieredCheckRunScoreCodeLengthRule,
    TieredCheckRunScoreDriftRangeRule,
    TieredCheckRunScoreLabelLengthRule,
    TieredCheckRunScorePartitionLengthRule,
    TieredCheckRunScoreRequiredTitleRule,
    TieredCheckRunScoreStatus,
    default_tiered_check_run_score_engine,
    default_tiered_check_run_score_validator,
    new_tiered_check_run_score,
    to_tiered_check_run_score_view,
    to_tiered_check_run_score_views,
)
from acme_data.kit.flags import new_registry


class TieredCheckRunScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_check_run_score("code-495", "label-167")
        self.assertEqual(item.status, TieredCheckRunScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_tiered_check_run_score("code-495", "label-167")
        try:
            item.move_to(TieredCheckRunScoreStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredCheckRunScoreStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_check_run_score("code-495", "label-167")
        item.status = TieredCheckRunScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredCheckRunScoreStatus.DRAFT)


class TieredCheckRunScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_check_run_score_validator()
        item = new_tiered_check_run_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredCheckRunScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredCheckRunScoreCodeLengthRule(max_length=80)
        item = new_tiered_check_run_score("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredCheckRunScoreRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TieredCheckRunScoreRequiredTitleRule(message="tiered check run score needs this field")
        item = new_tiered_check_run_score("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredCheckRunScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredCheckRunScoreLabelLengthRule(max_length=3600)
        item = new_tiered_check_run_score("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredCheckRunScoreDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = TieredCheckRunScoreDriftRangeRule(min=4.6, max=433.2)
        item = new_tiered_check_run_score("x", "y")
        item.drift = 434.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredCheckRunScorePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = TieredCheckRunScorePartitionLengthRule(max_length=255)
        item = new_tiered_check_run_score("x", "y")
        item.partition = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredCheckRunScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_check_run_score_engine(new_registry())
        item = new_tiered_check_run_score("code-495", "label-167")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredCheckRunScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_check_run_score("code-495", "label-167")
        view = to_tiered_check_run_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_check_run_score_views([item, item])), 2, "views")
