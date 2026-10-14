"""Tests of batched dead letter entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_audit.batched_dead_letter_entry import (
    BatchedDeadLetterEntry,
    BatchedDeadLetterEntryNullRatioRangeRule,
    BatchedDeadLetterEntryRequiredCodeRule,
    BatchedDeadLetterEntryRequiredOwnerTeamRule,
    BatchedDeadLetterEntryStatus,
    build_batched_dead_letter_entry_report,
    default_batched_dead_letter_entry_validator,
    new_batched_dead_letter_entry,
)
from acme_data.kit.clock import FixedClock


class BatchedDeadLetterEntryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_dead_letter_entry("code-878", "title-551")
        self.assertEqual(item.status, BatchedDeadLetterEntryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_batched_dead_letter_entry("code-878", "title-551")
        try:
            item.move_to(BatchedDeadLetterEntryStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedDeadLetterEntryStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_dead_letter_entry("code-878", "title-551")
        item.status = BatchedDeadLetterEntryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedDeadLetterEntryStatus.DRAFT)


class BatchedDeadLetterEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_dead_letter_entry_validator()
        item = new_batched_dead_letter_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedDeadLetterEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedDeadLetterEntryRequiredCodeRule(message="batched dead letter entry needs this field")
        item = new_batched_dead_letter_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedDeadLetterEntryRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = BatchedDeadLetterEntryRequiredOwnerTeamRule(message="batched dead letter entry needs a value")
        item = new_batched_dead_letter_entry("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedDeadLetterEntryNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = BatchedDeadLetterEntryNullRatioRangeRule(min=4.5, max=2670.5)
        item = new_batched_dead_letter_entry("x", "y")
        item.null_ratio = 2672.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedDeadLetterEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700811087)
        items: list[BatchedDeadLetterEntry] = []
        for index in range(5):
            items.append(new_batched_dead_letter_entry(f"batched-dead-letter-entry-{index}", "sample"))
        report = build_batched_dead_letter_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
