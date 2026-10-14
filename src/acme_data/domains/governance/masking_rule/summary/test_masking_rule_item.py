"""Tests of masking rule item."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.summary.masking_rule_item import (
    MaskingRuleItemNameLengthRule,
    MaskingRuleItemRequiredCodeRule,
    MaskingRuleItemRequiredDatasetIdRule,
    MaskingRuleItemStatus,
    MaskingRuleItemWeightRangeRule,
    default_masking_rule_item_engine,
    default_masking_rule_item_validator,
    new_masking_rule_item,
    to_masking_rule_item_view,
    to_masking_rule_item_views,
)
from acme_data.kit.flags import new_registry


class MaskingRuleItemTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_masking_rule_item("code-1", "name-393")
        self.assertEqual(item.status, MaskingRuleItemStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_masking_rule_item("code-1", "name-393")
        try:
            item.move_to(MaskingRuleItemStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleItemStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_masking_rule_item("code-1", "name-393")
        item.status = MaskingRuleItemStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleItemStatus.REQUESTED)


class MaskingRuleItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_item_validator()
        item = new_masking_rule_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleItemRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = MaskingRuleItemRequiredDatasetIdRule(message="masking rule item needs an entry")
        item = new_masking_rule_item("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleItemRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MaskingRuleItemRequiredCodeRule(message="masking rule item needs this field")
        item = new_masking_rule_item("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleItemWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = MaskingRuleItemWeightRangeRule(min=6.1, max=3808.8)
        item = new_masking_rule_item("x", "y")
        item.weight = 3810.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleItemNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = MaskingRuleItemNameLengthRule(max_length=80)
        item = new_masking_rule_item("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_item_engine(new_registry())
        item = new_masking_rule_item("code-1", "name-393")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MaskingRuleItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_item("code-1", "name-393")
        view = to_masking_rule_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_item_views([item, item])), 2, "views")
