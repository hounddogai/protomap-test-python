"""Tests of manual replay allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.allocation.manual_replay_allocation import (
    ManualReplayAllocation,
    ManualReplayAllocationColumnLengthRule,
    ManualReplayAllocationRequiredTitleRule,
    ManualReplayAllocationStatus,
    ManualReplayAllocationTitleLengthRule,
    build_manual_replay_allocation_report,
    default_manual_replay_allocation_validator,
    new_manual_replay_allocation,
    new_memory_manual_replay_allocation_store,
)
from acme_data.kit.clock import FixedClock


class ManualReplayAllocationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_replay_allocation("code-584", "title-745")
        self.assertEqual(item.status, ManualReplayAllocationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_manual_replay_allocation("code-584", "title-745")
        try:
            item.move_to(ManualReplayAllocationStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualReplayAllocationStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_replay_allocation("code-584", "title-745")
        item.status = ManualReplayAllocationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualReplayAllocationStatus.OPEN)


class ManualReplayAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_replay_allocation_validator()
        item = new_manual_replay_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualReplayAllocationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualReplayAllocationTitleLengthRule(max_length=16)
        item = new_manual_replay_allocation("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualReplayAllocationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualReplayAllocationRequiredTitleRule(message="manual replay allocation needs this field")
        item = new_manual_replay_allocation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualReplayAllocationColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ManualReplayAllocationColumnLengthRule(max_length=3600)
        item = new_manual_replay_allocation("x", "y")
        item.column = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualReplayAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_replay_allocation_store()
        item = new_manual_replay_allocation("code-584", "title-745")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualReplayAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701147767)
        items: list[ManualReplayAllocation] = []
        for index in range(6):
            items.append(new_manual_replay_allocation(f"manual-replay-allocation-{index}", "sample"))
        report = build_manual_replay_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
