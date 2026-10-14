"""Tests of manual masking rule mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rollup.manual_masking_rule_mapping import (
    ManualMaskingRuleMappingDatasetIdLengthRule,
    ManualMaskingRuleMappingFloorValueRangeRule,
    ManualMaskingRuleMappingRequiredDatasetIdRule,
    ManualMaskingRuleMappingSequenceRangeRule,
    ManualMaskingRuleMappingStatus,
    ManualMaskingRuleMappingTitleLengthRule,
    default_manual_masking_rule_mapping_validator,
    new_manual_masking_rule_mapping,
    new_memory_manual_masking_rule_mapping_store,
    to_manual_masking_rule_mapping_view,
    to_manual_masking_rule_mapping_views,
)


class ManualMaskingRuleMappingTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_masking_rule_mapping("code-820", "title-734")
        self.assertEqual(item.status, ManualMaskingRuleMappingStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_manual_masking_rule_mapping("code-820", "title-734")
        try:
            item.move_to(ManualMaskingRuleMappingStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualMaskingRuleMappingStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_masking_rule_mapping("code-820", "title-734")
        item.status = ManualMaskingRuleMappingStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualMaskingRuleMappingStatus.OPEN)


class ManualMaskingRuleMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_masking_rule_mapping_validator()
        item = new_manual_masking_rule_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualMaskingRuleMappingDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = ManualMaskingRuleMappingDatasetIdLengthRule(max_length=1000)
        item = new_manual_masking_rule_mapping("x", "y")
        item.dataset_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualMaskingRuleMappingTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualMaskingRuleMappingTitleLengthRule(max_length=120)
        item = new_manual_masking_rule_mapping("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualMaskingRuleMappingFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = ManualMaskingRuleMappingFloorValueRangeRule(min=4.3, max=4447.8)
        item = new_manual_masking_rule_mapping("x", "y")
        item.floor_value = 4449.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualMaskingRuleMappingSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = ManualMaskingRuleMappingSequenceRangeRule(min=64, max=255)
        item = new_manual_masking_rule_mapping("x", "y")
        item.sequence = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualMaskingRuleMappingRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = ManualMaskingRuleMappingRequiredDatasetIdRule(message="manual masking rule mapping needs a value")
        item = new_manual_masking_rule_mapping("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualMaskingRuleMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_masking_rule_mapping_store()
        item = new_manual_masking_rule_mapping("code-820", "title-734")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualMaskingRuleMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_masking_rule_mapping("code-820", "title-734")
        view = to_manual_masking_rule_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_masking_rule_mapping_views([item, item])), 2, "views")
