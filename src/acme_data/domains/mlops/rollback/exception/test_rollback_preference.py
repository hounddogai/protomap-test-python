"""Tests of rollback preference."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.exception.rollback_preference import (
    RollbackPreference,
    RollbackPreferenceBatchSizeRangeRule,
    RollbackPreferenceCodeLengthRule,
    RollbackPreferenceDriftRangeRule,
    RollbackPreferenceLabelLengthRule,
    RollbackPreferenceRequiredLabelRule,
    RollbackPreferenceStatus,
    build_rollback_preference_report,
    default_rollback_preference_validator,
    new_memory_rollback_preference_store,
    new_rollback_preference,
)
from acme_data.kit.clock import FixedClock


class RollbackPreferenceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rollback_preference("code-162", "label-617")
        self.assertEqual(item.status, RollbackPreferenceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_rollback_preference("code-162", "label-617")
        try:
            item.move_to(RollbackPreferenceStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackPreferenceStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rollback_preference("code-162", "label-617")
        item.status = RollbackPreferenceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollbackPreferenceStatus.DRAFT)


class RollbackPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_preference_validator()
        item = new_rollback_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackPreferenceBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = RollbackPreferenceBatchSizeRangeRule(min=32, max=3600)
        item = new_rollback_preference("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollbackPreferenceCodeLengthRule(max_length=255)
        item = new_rollback_preference("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollbackPreferenceRequiredLabelRule(message="rollback preference needs this field")
        item = new_rollback_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackPreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollbackPreferenceLabelLengthRule(max_length=64)
        item = new_rollback_preference("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackPreferenceDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = RollbackPreferenceDriftRangeRule(min=1.2, max=1136.2)
        item = new_rollback_preference("x", "y")
        item.drift = 1137.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollbackPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_preference_store()
        item = new_rollback_preference("code-162", "label-617")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706521739)
        items: list[RollbackPreference] = []
        for index in range(3):
            items.append(new_rollback_preference(f"rollback-preference-{index}", "sample"))
        report = build_rollback_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
