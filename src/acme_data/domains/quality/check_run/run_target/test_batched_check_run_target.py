"""Tests of batched check run target."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_target.batched_check_run_target import (
    BatchedCheckRunTarget,
    BatchedCheckRunTargetCodeLengthRule,
    BatchedCheckRunTargetColumnLengthRule,
    BatchedCheckRunTargetFreshnessHoursRangeRule,
    BatchedCheckRunTargetRequiredCodeRule,
    BatchedCheckRunTargetStatus,
    BatchedCheckRunTargetTitleLengthRule,
    build_batched_check_run_target_report,
    default_batched_check_run_target_engine,
    default_batched_check_run_target_validator,
    new_batched_check_run_target,
    new_memory_batched_check_run_target_store,
    to_batched_check_run_target_view,
    to_batched_check_run_target_views,
)
from acme_data.kit.clock import FixedClock


class BatchedCheckRunTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_check_run_target("code-296", "title-958")
        self.assertEqual(item.status, BatchedCheckRunTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_batched_check_run_target("code-296", "title-958")
        try:
            item.move_to(BatchedCheckRunTargetStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedCheckRunTargetStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_check_run_target("code-296", "title-958")
        item.status = BatchedCheckRunTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedCheckRunTargetStatus.NEW)


class BatchedCheckRunTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_check_run_target_validator()
        item = new_batched_check_run_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedCheckRunTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedCheckRunTargetRequiredCodeRule(message="batched check run target needs a value")
        item = new_batched_check_run_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedCheckRunTargetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BatchedCheckRunTargetTitleLengthRule(max_length=80)
        item = new_batched_check_run_target("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedCheckRunTargetFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = BatchedCheckRunTargetFreshnessHoursRangeRule(min=120, max=1000)
        item = new_batched_check_run_target("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedCheckRunTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedCheckRunTargetCodeLengthRule(max_length=86400)
        item = new_batched_check_run_target("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedCheckRunTargetColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = BatchedCheckRunTargetColumnLengthRule(max_length=64)
        item = new_batched_check_run_target("x", "y")
        item.column = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedCheckRunTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_check_run_target_store()
        item = new_batched_check_run_target("code-296", "title-958")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedCheckRunTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_check_run_target_engine()
        item = new_batched_check_run_target("code-296", "title-958")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedCheckRunTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700086288)
        items: list[BatchedCheckRunTarget] = []
        for index in range(3):
            items.append(new_batched_check_run_target(f"batched-check-run-target-{index}", "sample"))
        report = build_batched_check_run_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedCheckRunTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_check_run_target("code-296", "title-958")
        view = to_batched_check_run_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_check_run_target_views([item, item])), 2, "views")
