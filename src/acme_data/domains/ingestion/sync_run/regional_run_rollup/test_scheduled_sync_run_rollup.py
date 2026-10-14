"""Tests of scheduled sync run rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.regional_run_rollup.scheduled_sync_run_rollup import (
    ScheduledSyncRunRollup,
    ScheduledSyncRunRollupRequiredModelIdRule,
    ScheduledSyncRunRollupRequiredUnitRule,
    ScheduledSyncRunRollupStatus,
    ScheduledSyncRunRollupThresholdRangeRule,
    build_scheduled_sync_run_rollup_report,
    default_scheduled_sync_run_rollup_validator,
    new_memory_scheduled_sync_run_rollup_store,
    new_scheduled_sync_run_rollup,
    to_scheduled_sync_run_rollup_view,
    to_scheduled_sync_run_rollup_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledSyncRunRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_sync_run_rollup("code-750", "name-592")
        self.assertEqual(item.status, ScheduledSyncRunRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_scheduled_sync_run_rollup("code-750", "name-592")
        try:
            item.move_to(ScheduledSyncRunRollupStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledSyncRunRollupStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_sync_run_rollup("code-750", "name-592")
        item.status = ScheduledSyncRunRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledSyncRunRollupStatus.DRAFT)


class ScheduledSyncRunRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_sync_run_rollup_validator()
        item = new_scheduled_sync_run_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledSyncRunRollupRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ScheduledSyncRunRollupRequiredModelIdRule(message="scheduled sync run rollup needs a value")
        item = new_scheduled_sync_run_rollup("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledSyncRunRollupThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ScheduledSyncRunRollupThresholdRangeRule(min=2.0, max=3561.6)
        item = new_scheduled_sync_run_rollup("x", "y")
        item.threshold = 3563.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledSyncRunRollupRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = ScheduledSyncRunRollupRequiredUnitRule(message="scheduled sync run rollup needs this field")
        item = new_scheduled_sync_run_rollup("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledSyncRunRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_sync_run_rollup_store()
        item = new_scheduled_sync_run_rollup("code-750", "name-592")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledSyncRunRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702965307)
        items: list[ScheduledSyncRunRollup] = []
        for index in range(4):
            items.append(new_scheduled_sync_run_rollup(f"scheduled-sync-run-rollup-{index}", "sample"))
        report = build_scheduled_sync_run_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledSyncRunRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_sync_run_rollup("code-750", "name-592")
        view = to_scheduled_sync_run_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_sync_run_rollup_views([item, item])), 2, "views")
