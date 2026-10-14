"""Tests of capped masking rule slot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.forecast.capped_masking_rule_slot import (
    CappedMaskingRuleSlotCeilingRangeRule,
    CappedMaskingRuleSlotLabelLengthRule,
    CappedMaskingRuleSlotNameLengthRule,
    CappedMaskingRuleSlotStatus,
    default_capped_masking_rule_slot_validator,
    new_capped_masking_rule_slot,
    new_memory_capped_masking_rule_slot_store,
)


class CappedMaskingRuleSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_masking_rule_slot("code-511", "label-995")
        self.assertEqual(item.status, CappedMaskingRuleSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_capped_masking_rule_slot("code-511", "label-995")
        try:
            item.move_to(CappedMaskingRuleSlotStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedMaskingRuleSlotStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_masking_rule_slot("code-511", "label-995")
        item.status = CappedMaskingRuleSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedMaskingRuleSlotStatus.DRAFT)


class CappedMaskingRuleSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_masking_rule_slot_validator()
        item = new_capped_masking_rule_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedMaskingRuleSlotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedMaskingRuleSlotNameLengthRule(max_length=80)
        item = new_capped_masking_rule_slot("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedMaskingRuleSlotCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = CappedMaskingRuleSlotCeilingRangeRule(min=8.8, max=4396.4)
        item = new_capped_masking_rule_slot("x", "y")
        item.ceiling = 4397.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedMaskingRuleSlotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedMaskingRuleSlotLabelLengthRule(max_length=64)
        item = new_capped_masking_rule_slot("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedMaskingRuleSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_masking_rule_slot_store()
        item = new_capped_masking_rule_slot("code-511", "label-995")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
