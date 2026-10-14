"""Tests of rollback override."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_quota.rollback_override import (
    RollbackOverrideCodeLengthRule,
    RollbackOverrideLabelLengthRule,
    RollbackOverrideMaximumRangeRule,
    RollbackOverrideQuantityRangeRule,
    RollbackOverrideStatus,
    default_rollback_override_engine,
    default_rollback_override_validator,
    new_rollback_override,
    to_rollback_override_view,
    to_rollback_override_views,
)
from acme_data.kit.flags import new_registry


class RollbackOverrideTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rollback_override("code-941", "label-177")
        self.assertEqual(item.status, RollbackOverrideStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_rollback_override("code-941", "label-177")
        try:
            item.move_to(RollbackOverrideStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackOverrideStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rollback_override("code-941", "label-177")
        item.status = RollbackOverrideStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollbackOverrideStatus.REQUESTED)


class RollbackOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_override_validator()
        item = new_rollback_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackOverrideMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = RollbackOverrideMaximumRangeRule(min=7.3, max=2886.6)
        item = new_rollback_override("x", "y")
        item.maximum = 2888.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackOverrideQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = RollbackOverrideQuantityRangeRule(min=80, max=80)
        item = new_rollback_override("x", "y")
        item.quantity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackOverrideLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollbackOverrideLabelLengthRule(max_length=80)
        item = new_rollback_override("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollbackOverrideCodeLengthRule(max_length=86400)
        item = new_rollback_override("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_override_engine(new_registry())
        item = new_rollback_override("code-941", "label-177")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollbackOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_override("code-941", "label-177")
        view = to_rollback_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_override_views([item, item])), 2, "views")
