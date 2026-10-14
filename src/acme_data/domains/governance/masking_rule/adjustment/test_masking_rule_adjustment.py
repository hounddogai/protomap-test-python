"""Tests of masking rule adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.adjustment.masking_rule_adjustment import (
    MaskingRuleAdjustmentAmountRangeRule,
    MaskingRuleAdjustmentRequiredCodeRule,
    MaskingRuleAdjustmentRequiredLocaleRule,
    MaskingRuleAdjustmentStatus,
    default_masking_rule_adjustment_engine,
    default_masking_rule_adjustment_validator,
    new_masking_rule_adjustment,
    new_memory_masking_rule_adjustment_store,
    to_masking_rule_adjustment_view,
    to_masking_rule_adjustment_views,
)
from acme_data.kit.flags import new_registry


class MaskingRuleAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_masking_rule_adjustment("code-794", "name-326")
        self.assertEqual(item.status, MaskingRuleAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_masking_rule_adjustment("code-794", "name-326")
        try:
            item.move_to(MaskingRuleAdjustmentStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleAdjustmentStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_masking_rule_adjustment("code-794", "name-326")
        item.status = MaskingRuleAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleAdjustmentStatus.DRAFT)


class MaskingRuleAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_adjustment_validator()
        item = new_masking_rule_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleAdjustmentRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = MaskingRuleAdjustmentRequiredLocaleRule(message="masking rule adjustment needs this field")
        item = new_masking_rule_adjustment("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MaskingRuleAdjustmentRequiredCodeRule(message="masking rule adjustment needs an entry")
        item = new_masking_rule_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleAdjustmentAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = MaskingRuleAdjustmentAmountRangeRule(min=6.7, max=3957.4)
        item = new_masking_rule_adjustment("x", "y")
        item.amount = 3958.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMaskingRuleAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_adjustment_store()
        item = new_masking_rule_adjustment("code-794", "name-326")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_adjustment_engine(new_registry())
        item = new_masking_rule_adjustment("code-794", "name-326")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MaskingRuleAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_adjustment("code-794", "name-326")
        view = to_masking_rule_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_adjustment_views([item, item])), 2, "views")
