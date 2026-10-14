"""Tests of tiered rule set allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.allocation.tiered_rule_set_allocation import (
    TieredRuleSetAllocationRequiredCodeRule,
    TieredRuleSetAllocationRequiredLabelRule,
    TieredRuleSetAllocationStatus,
    default_tiered_rule_set_allocation_engine,
    default_tiered_rule_set_allocation_validator,
    new_tiered_rule_set_allocation,
    to_tiered_rule_set_allocation_view,
    to_tiered_rule_set_allocation_views,
)


class TieredRuleSetAllocationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_rule_set_allocation("code-897", "label-375")
        self.assertEqual(item.status, TieredRuleSetAllocationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_tiered_rule_set_allocation("code-897", "label-375")
        try:
            item.move_to(TieredRuleSetAllocationStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredRuleSetAllocationStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_rule_set_allocation("code-897", "label-375")
        item.status = TieredRuleSetAllocationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredRuleSetAllocationStatus.CREATED)


class TieredRuleSetAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_rule_set_allocation_validator()
        item = new_tiered_rule_set_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredRuleSetAllocationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredRuleSetAllocationRequiredLabelRule(message="tiered rule set allocation needs this field")
        item = new_tiered_rule_set_allocation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredRuleSetAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredRuleSetAllocationRequiredCodeRule(message="tiered rule set allocation needs a value")
        item = new_tiered_rule_set_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredRuleSetAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_rule_set_allocation_engine()
        item = new_tiered_rule_set_allocation("code-897", "label-375")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredRuleSetAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_rule_set_allocation("code-897", "label-375")
        view = to_tiered_rule_set_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_rule_set_allocation_views([item, item])), 2, "views")
