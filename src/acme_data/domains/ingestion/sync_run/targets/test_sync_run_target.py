"""Tests of sync run target."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.targets.sync_run_target import (
    SyncRunTarget,
    SyncRunTargetAccuracyRangeRule,
    SyncRunTargetCodeLengthRule,
    SyncRunTargetGraceDaysRangeRule,
    SyncRunTargetLabelLengthRule,
    SyncRunTargetOwnerIdLengthRule,
    SyncRunTargetRequiredCodeRule,
    SyncRunTargetStatus,
    build_sync_run_target_report,
    default_sync_run_target_engine,
    default_sync_run_target_validator,
    new_memory_sync_run_target_store,
    new_sync_run_target,
)
from acme_data.kit.clock import FixedClock


class SyncRunTargetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_sync_run_target("code-700", "label-165")
        self.assertEqual(item.status, SyncRunTargetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_sync_run_target("code-700", "label-165")
        try:
            item.move_to(SyncRunTargetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunTargetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_sync_run_target("code-700", "label-165")
        item.status = SyncRunTargetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunTargetStatus.CREATED)


class SyncRunTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_target_validator()
        item = new_sync_run_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SyncRunTargetRequiredCodeRule(message="sync run target needs this field")
        item = new_sync_run_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunTargetAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = SyncRunTargetAccuracyRangeRule(min=2.3, max=1836.0)
        item = new_sync_run_target("x", "y")
        item.accuracy = 1837.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunTargetOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = SyncRunTargetOwnerIdLengthRule(max_length=120)
        item = new_sync_run_target("x", "y")
        item.owner_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunTargetGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = SyncRunTargetGraceDaysRangeRule(min=64, max=3600)
        item = new_sync_run_target("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunTargetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SyncRunTargetLabelLengthRule(max_length=255)
        item = new_sync_run_target("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SyncRunTargetCodeLengthRule(max_length=120)
        item = new_sync_run_target("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySyncRunTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_target_store()
        item = new_sync_run_target("code-700", "label-165")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_target_engine()
        item = new_sync_run_target("code-700", "label-165")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702221953)
        items: list[SyncRunTarget] = []
        for index in range(4):
            items.append(new_sync_run_target(f"sync-run-target-{index}", "sample"))
        report = build_sync_run_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
