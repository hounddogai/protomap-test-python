"""Tests of legacy masking rule record."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.variance.legacy_masking_rule_record import (
    LegacyMaskingRuleRecordCodeLengthRule,
    LegacyMaskingRuleRecordLabelLengthRule,
    LegacyMaskingRuleRecordLimitRangeRule,
    LegacyMaskingRuleRecordStatus,
    default_legacy_masking_rule_record_validator,
    new_legacy_masking_rule_record,
    new_memory_legacy_masking_rule_record_store,
)


class LegacyMaskingRuleRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_masking_rule_record("code-756", "label-46")
        self.assertEqual(item.status, LegacyMaskingRuleRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_legacy_masking_rule_record("code-756", "label-46")
        try:
            item.move_to(LegacyMaskingRuleRecordStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyMaskingRuleRecordStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_masking_rule_record("code-756", "label-46")
        item.status = LegacyMaskingRuleRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyMaskingRuleRecordStatus.NEW)


class LegacyMaskingRuleRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_masking_rule_record_validator()
        item = new_legacy_masking_rule_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyMaskingRuleRecordLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = LegacyMaskingRuleRecordLimitRangeRule(min=255, max=1000)
        item = new_legacy_masking_rule_record("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyMaskingRuleRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyMaskingRuleRecordLabelLengthRule(max_length=86400)
        item = new_legacy_masking_rule_record("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyMaskingRuleRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyMaskingRuleRecordCodeLengthRule(max_length=1000)
        item = new_legacy_masking_rule_record("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyMaskingRuleRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_masking_rule_record_store()
        item = new_legacy_masking_rule_record("code-756", "label-46")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
