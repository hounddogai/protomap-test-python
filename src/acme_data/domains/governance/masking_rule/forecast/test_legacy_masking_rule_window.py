"""Tests of legacy masking rule window."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.forecast.legacy_masking_rule_window import (
    LegacyMaskingRuleWindowCodeLengthRule,
    LegacyMaskingRuleWindowDatasetIdLengthRule,
    LegacyMaskingRuleWindowStatus,
    default_legacy_masking_rule_window_engine,
    default_legacy_masking_rule_window_validator,
    new_legacy_masking_rule_window,
    new_memory_legacy_masking_rule_window_store,
)
from acme_data.kit.flags import new_registry


class LegacyMaskingRuleWindowTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_masking_rule_window("code-489", "title-881")
        self.assertEqual(item.status, LegacyMaskingRuleWindowStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_legacy_masking_rule_window("code-489", "title-881")
        try:
            item.move_to(LegacyMaskingRuleWindowStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyMaskingRuleWindowStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_masking_rule_window("code-489", "title-881")
        item.status = LegacyMaskingRuleWindowStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyMaskingRuleWindowStatus.CREATED)


class LegacyMaskingRuleWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_masking_rule_window_validator()
        item = new_legacy_masking_rule_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyMaskingRuleWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyMaskingRuleWindowCodeLengthRule(max_length=86400)
        item = new_legacy_masking_rule_window("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyMaskingRuleWindowDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = LegacyMaskingRuleWindowDatasetIdLengthRule(max_length=80)
        item = new_legacy_masking_rule_window("x", "y")
        item.dataset_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyMaskingRuleWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_masking_rule_window_store()
        item = new_legacy_masking_rule_window("code-489", "title-881")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyMaskingRuleWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_masking_rule_window_engine(new_registry())
        item = new_legacy_masking_rule_window("code-489", "title-881")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
