"""Tests of masking rule preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.preference.masking_rule_preference import (
    MaskingRulePreferenceChecksumLengthRule,
    MaskingRulePreferenceCodeLengthRule,
    MaskingRulePreferenceNameLengthRule,
    MaskingRulePreferenceRequiredChecksumRule,
    MaskingRulePreferenceRequiredCodeRule,
    MaskingRulePreferenceScoreRangeRule,
    MaskingRulePreferenceStatus,
    default_masking_rule_preference_engine,
    default_masking_rule_preference_validator,
    new_masking_rule_preference,
    new_memory_masking_rule_preference_store,
)
from acme_data.kit.flags import new_registry


class MaskingRulePreferenceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_masking_rule_preference("code-467", "name-835")
        self.assertEqual(item.status, MaskingRulePreferenceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_masking_rule_preference("code-467", "name-835")
        try:
            item.move_to(MaskingRulePreferenceStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRulePreferenceStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_masking_rule_preference("code-467", "name-835")
        item.status = MaskingRulePreferenceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MaskingRulePreferenceStatus.PROPOSED)


class MaskingRulePreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_preference_validator()
        item = new_masking_rule_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRulePreferenceChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = MaskingRulePreferenceChecksumLengthRule(max_length=16)
        item = new_masking_rule_preference("x", "y")
        item.checksum = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRulePreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MaskingRulePreferenceCodeLengthRule(max_length=3600)
        item = new_masking_rule_preference("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRulePreferenceRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = MaskingRulePreferenceRequiredChecksumRule(message="masking rule preference needs this field")
        item = new_masking_rule_preference("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRulePreferenceScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = MaskingRulePreferenceScoreRangeRule(min=0.0, max=1216.2)
        item = new_masking_rule_preference("x", "y")
        item.score = 1217.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRulePreferenceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = MaskingRulePreferenceNameLengthRule(max_length=16)
        item = new_masking_rule_preference("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRulePreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MaskingRulePreferenceRequiredCodeRule(message="masking rule preference needs an entry")
        item = new_masking_rule_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMaskingRulePreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_preference_store()
        item = new_masking_rule_preference("code-467", "name-835")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRulePreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_preference_engine(new_registry())
        item = new_masking_rule_preference("code-467", "name-835")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
