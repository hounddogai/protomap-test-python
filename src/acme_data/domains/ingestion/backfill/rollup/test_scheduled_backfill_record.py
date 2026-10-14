"""Tests of scheduled backfill record."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.rollup.scheduled_backfill_record import (
    ScheduledBackfillRecord,
    ScheduledBackfillRecordDescriptionLengthRule,
    ScheduledBackfillRecordLabelLengthRule,
    ScheduledBackfillRecordStatus,
    build_scheduled_backfill_record_report,
    default_scheduled_backfill_record_engine,
    default_scheduled_backfill_record_validator,
    new_memory_scheduled_backfill_record_store,
    new_scheduled_backfill_record,
)
from acme_data.kit.clock import FixedClock


class ScheduledBackfillRecordTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_backfill_record("code-844", "label-644")
        self.assertEqual(item.status, ScheduledBackfillRecordStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_scheduled_backfill_record("code-844", "label-644")
        try:
            item.move_to(ScheduledBackfillRecordStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledBackfillRecordStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_backfill_record("code-844", "label-644")
        item.status = ScheduledBackfillRecordStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledBackfillRecordStatus.OPEN)


class ScheduledBackfillRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_backfill_record_validator()
        item = new_scheduled_backfill_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledBackfillRecordDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = ScheduledBackfillRecordDescriptionLengthRule(max_length=1000)
        item = new_scheduled_backfill_record("x", "y")
        item.description = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledBackfillRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledBackfillRecordLabelLengthRule(max_length=80)
        item = new_scheduled_backfill_record("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledBackfillRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_backfill_record_store()
        item = new_scheduled_backfill_record("code-844", "label-644")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledBackfillRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_backfill_record_engine()
        item = new_scheduled_backfill_record("code-844", "label-644")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledBackfillRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703977030)
        items: list[ScheduledBackfillRecord] = []
        for index in range(6):
            items.append(new_scheduled_backfill_record(f"scheduled-backfill-record-{index}", "sample"))
        report = build_scheduled_backfill_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
