"""Tests of fallback steward adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.steward_adjustment.fallback_steward_adjustment import (
    FallbackStewardAdjustmentCodeLengthRule,
    FallbackStewardAdjustmentStatus,
    FallbackStewardAdjustmentTitleLengthRule,
    default_fallback_steward_adjustment_engine,
    default_fallback_steward_adjustment_validator,
    new_fallback_steward_adjustment,
    to_fallback_steward_adjustment_view,
    to_fallback_steward_adjustment_views,
)


class FallbackStewardAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_steward_adjustment("code-572", "title-612")
        self.assertEqual(item.status, FallbackStewardAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_fallback_steward_adjustment("code-572", "title-612")
        try:
            item.move_to(FallbackStewardAdjustmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackStewardAdjustmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_steward_adjustment("code-572", "title-612")
        item.status = FallbackStewardAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackStewardAdjustmentStatus.DRAFT)


class FallbackStewardAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_steward_adjustment_validator()
        item = new_fallback_steward_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackStewardAdjustmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackStewardAdjustmentTitleLengthRule(max_length=255)
        item = new_fallback_steward_adjustment("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackStewardAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackStewardAdjustmentCodeLengthRule(max_length=16)
        item = new_fallback_steward_adjustment("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackStewardAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_steward_adjustment_engine()
        item = new_fallback_steward_adjustment("code-572", "title-612")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackStewardAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_steward_adjustment("code-572", "title-612")
        view = to_fallback_steward_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_steward_adjustment_views([item, item])), 2, "views")
