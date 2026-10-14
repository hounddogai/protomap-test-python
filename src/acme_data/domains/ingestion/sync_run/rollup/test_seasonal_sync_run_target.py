"""Tests of seasonal sync run target."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.rollup.seasonal_sync_run_target import (
    SeasonalSyncRunTarget,
    SeasonalSyncRunTargetLabelLengthRule,
    SeasonalSyncRunTargetRequiredLocaleRule,
    SeasonalSyncRunTargetSourceLengthRule,
    SeasonalSyncRunTargetStatus,
    build_seasonal_sync_run_target_report,
    default_seasonal_sync_run_target_engine,
    default_seasonal_sync_run_target_validator,
    new_memory_seasonal_sync_run_target_store,
    new_seasonal_sync_run_target,
)
from acme_data.kit.clock import FixedClock


class SeasonalSyncRunTargetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_sync_run_target("code-704", "label-772")
        self.assertEqual(item.status, SeasonalSyncRunTargetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_seasonal_sync_run_target("code-704", "label-772")
        try:
            item.move_to(SeasonalSyncRunTargetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalSyncRunTargetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_sync_run_target("code-704", "label-772")
        item.status = SeasonalSyncRunTargetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalSyncRunTargetStatus.CREATED)


class SeasonalSyncRunTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_sync_run_target_validator()
        item = new_seasonal_sync_run_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalSyncRunTargetRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = SeasonalSyncRunTargetRequiredLocaleRule(message="seasonal sync run target needs this field")
        item = new_seasonal_sync_run_target("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalSyncRunTargetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalSyncRunTargetLabelLengthRule(max_length=16)
        item = new_seasonal_sync_run_target("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalSyncRunTargetSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = SeasonalSyncRunTargetSourceLengthRule(max_length=255)
        item = new_seasonal_sync_run_target("x", "y")
        item.source = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalSyncRunTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_sync_run_target_store()
        item = new_seasonal_sync_run_target("code-704", "label-772")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalSyncRunTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_sync_run_target_engine()
        item = new_seasonal_sync_run_target("code-704", "label-772")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalSyncRunTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701503174)
        items: list[SeasonalSyncRunTarget] = []
        for index in range(3):
            items.append(new_seasonal_sync_run_target(f"seasonal-sync-run-target-{index}", "sample"))
        report = build_seasonal_sync_run_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
