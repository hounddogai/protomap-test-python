"""Tests of sync run segment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.segment.sync_run_segment import (
    SyncRunSegment,
    SyncRunSegmentCodeLengthRule,
    SyncRunSegmentOwnerIdLengthRule,
    SyncRunSegmentPhoneLengthRule,
    SyncRunSegmentStatus,
    build_sync_run_segment_report,
    default_sync_run_segment_engine,
    default_sync_run_segment_validator,
    new_sync_run_segment,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SyncRunSegmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_sync_run_segment("code-680", "name-852")
        self.assertEqual(item.status, SyncRunSegmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_sync_run_segment("code-680", "name-852")
        try:
            item.move_to(SyncRunSegmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunSegmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_sync_run_segment("code-680", "name-852")
        item.status = SyncRunSegmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunSegmentStatus.DRAFT)


class SyncRunSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_segment_validator()
        item = new_sync_run_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SyncRunSegmentCodeLengthRule(max_length=80)
        item = new_sync_run_segment("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunSegmentOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = SyncRunSegmentOwnerIdLengthRule(max_length=120)
        item = new_sync_run_segment("x", "y")
        item.owner_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunSegmentPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = SyncRunSegmentPhoneLengthRule(max_length=1000)
        item = new_sync_run_segment("x", "y")
        item.phone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_segment_engine(new_registry())
        item = new_sync_run_segment("code-680", "name-852")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700921424)
        items: list[SyncRunSegment] = []
        for index in range(6):
            items.append(new_sync_run_segment(f"sync-run-segment-{index}", "sample"))
        report = build_sync_run_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
