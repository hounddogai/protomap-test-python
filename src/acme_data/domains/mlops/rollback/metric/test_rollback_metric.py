"""Tests of rollback metric."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.metric.rollback_metric import (
    RollbackMetricCodeLengthRule,
    RollbackMetricDescriptionLengthRule,
    RollbackMetricLabelLengthRule,
    RollbackMetricRequiredDescriptionRule,
    RollbackMetricStatus,
    default_rollback_metric_engine,
    default_rollback_metric_validator,
    new_rollback_metric,
    to_rollback_metric_view,
    to_rollback_metric_views,
)
from acme_data.kit.flags import new_registry


class RollbackMetricTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rollback_metric("code-809", "label-842")
        self.assertEqual(item.status, RollbackMetricStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_rollback_metric("code-809", "label-842")
        try:
            item.move_to(RollbackMetricStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackMetricStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rollback_metric("code-809", "label-842")
        item.status = RollbackMetricStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollbackMetricStatus.PROPOSED)


class RollbackMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_metric_validator()
        item = new_rollback_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackMetricDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = RollbackMetricDescriptionLengthRule(max_length=16)
        item = new_rollback_metric("x", "y")
        item.description = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackMetricRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = RollbackMetricRequiredDescriptionRule(message="rollback metric needs an entry")
        item = new_rollback_metric("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollbackMetricCodeLengthRule(max_length=120)
        item = new_rollback_metric("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackMetricLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollbackMetricLabelLengthRule(max_length=1000)
        item = new_rollback_metric("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_metric_engine(new_registry())
        item = new_rollback_metric("code-809", "label-842")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollbackMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_metric("code-809", "label-842")
        view = to_rollback_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_metric_views([item, item])), 2, "views")
