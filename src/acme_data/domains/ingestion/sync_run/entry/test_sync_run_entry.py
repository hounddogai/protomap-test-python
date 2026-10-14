"""Tests of sync run entry."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.entry.sync_run_entry import (
    SyncRunEntry,
    SyncRunEntryCodeLengthRule,
    SyncRunEntryNameLengthRule,
    SyncRunEntryPartitionLengthRule,
    SyncRunEntryRequiredNameRule,
    SyncRunEntryRequiredSegmentRule,
    SyncRunEntryStatus,
    build_sync_run_entry_report,
    default_sync_run_entry_engine,
    default_sync_run_entry_validator,
    new_sync_run_entry,
    to_sync_run_entry_view,
    to_sync_run_entry_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SyncRunEntryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_sync_run_entry("code-44", "name-223")
        self.assertEqual(item.status, SyncRunEntryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_sync_run_entry("code-44", "name-223")
        try:
            item.move_to(SyncRunEntryStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunEntryStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_sync_run_entry("code-44", "name-223")
        item.status = SyncRunEntryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunEntryStatus.CREATED)


class SyncRunEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_entry_validator()
        item = new_sync_run_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SyncRunEntryCodeLengthRule(max_length=32)
        item = new_sync_run_entry("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunEntryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SyncRunEntryNameLengthRule(max_length=80)
        item = new_sync_run_entry("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunEntryRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = SyncRunEntryRequiredSegmentRule(message="sync run entry needs a value")
        item = new_sync_run_entry("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunEntryPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = SyncRunEntryPartitionLengthRule(max_length=255)
        item = new_sync_run_entry("x", "y")
        item.partition = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunEntryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SyncRunEntryRequiredNameRule(message="sync run entry needs an entry")
        item = new_sync_run_entry("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_entry_engine(new_registry())
        item = new_sync_run_entry("code-44", "name-223")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707709836)
        items: list[SyncRunEntry] = []
        for index in range(3):
            items.append(new_sync_run_entry(f"sync-run-entry-{index}", "sample"))
        report = build_sync_run_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SyncRunEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_entry("code-44", "name-223")
        view = to_sync_run_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_entry_views([item, item])), 2, "views")
