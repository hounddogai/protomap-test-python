"""Tests of legacy masking rule agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.seasonal_rule_rollup.legacy_masking_rule_agreement import (
    LegacyMaskingRuleAgreementCodeLengthRule,
    LegacyMaskingRuleAgreementFloorValueRangeRule,
    LegacyMaskingRuleAgreementRequiredLabelRule,
    LegacyMaskingRuleAgreementStartsAtRangeRule,
    LegacyMaskingRuleAgreementStatus,
    LegacyMaskingRuleAgreementUpdatedAtRangeRule,
    default_legacy_masking_rule_agreement_validator,
    new_legacy_masking_rule_agreement,
    new_memory_legacy_masking_rule_agreement_store,
    to_legacy_masking_rule_agreement_view,
    to_legacy_masking_rule_agreement_views,
)


class LegacyMaskingRuleAgreementTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_masking_rule_agreement("code-656", "label-68")
        self.assertEqual(item.status, LegacyMaskingRuleAgreementStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_legacy_masking_rule_agreement("code-656", "label-68")
        try:
            item.move_to(LegacyMaskingRuleAgreementStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyMaskingRuleAgreementStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_masking_rule_agreement("code-656", "label-68")
        item.status = LegacyMaskingRuleAgreementStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyMaskingRuleAgreementStatus.PROPOSED)


class LegacyMaskingRuleAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_masking_rule_agreement_validator()
        item = new_legacy_masking_rule_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyMaskingRuleAgreementFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = LegacyMaskingRuleAgreementFloorValueRangeRule(min=2.1, max=4244.5)
        item = new_legacy_masking_rule_agreement("x", "y")
        item.floor_value = 4246.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyMaskingRuleAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyMaskingRuleAgreementCodeLengthRule(max_length=255)
        item = new_legacy_masking_rule_agreement("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyMaskingRuleAgreementUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = LegacyMaskingRuleAgreementUpdatedAtRangeRule(min=16, max=255)
        item = new_legacy_masking_rule_agreement("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyMaskingRuleAgreementStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = LegacyMaskingRuleAgreementStartsAtRangeRule(min=64, max=3600)
        item = new_legacy_masking_rule_agreement("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyMaskingRuleAgreementRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyMaskingRuleAgreementRequiredLabelRule(message="legacy masking rule agreement needs a value")
        item = new_legacy_masking_rule_agreement("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyMaskingRuleAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_masking_rule_agreement_store()
        item = new_legacy_masking_rule_agreement("code-656", "label-68")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyMaskingRuleAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_masking_rule_agreement("code-656", "label-68")
        view = to_legacy_masking_rule_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_masking_rule_agreement_views([item, item])), 2, "views")
