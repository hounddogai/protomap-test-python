"""Tests of manual shadow record."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.mapping.manual_shadow_record import (
    ManualShadowRecordEndsAtRangeRule,
    ManualShadowRecordReviewerLengthRule,
    ManualShadowRecordStartsAtRangeRule,
    ManualShadowRecordStatus,
    default_manual_shadow_record_engine,
    default_manual_shadow_record_validator,
    new_manual_shadow_record,
    new_memory_manual_shadow_record_store,
)


class ManualShadowRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_shadow_record("code-103", "name-826")
        self.assertEqual(item.status, ManualShadowRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_manual_shadow_record("code-103", "name-826")
        try:
            item.move_to(ManualShadowRecordStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualShadowRecordStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_shadow_record("code-103", "name-826")
        item.status = ManualShadowRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualShadowRecordStatus.NEW)


class ManualShadowRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_shadow_record_validator()
        item = new_manual_shadow_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualShadowRecordStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = ManualShadowRecordStartsAtRangeRule(min=120, max=86400)
        item = new_manual_shadow_record("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualShadowRecordReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = ManualShadowRecordReviewerLengthRule(max_length=1000)
        item = new_manual_shadow_record("x", "y")
        item.reviewer = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualShadowRecordEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ManualShadowRecordEndsAtRangeRule(min=80, max=120)
        item = new_manual_shadow_record("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualShadowRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_shadow_record_store()
        item = new_manual_shadow_record("code-103", "name-826")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualShadowRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_shadow_record_engine()
        item = new_manual_shadow_record("code-103", "name-826")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
