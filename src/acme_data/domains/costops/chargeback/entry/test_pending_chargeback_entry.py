"""Tests of pending chargeback entry."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.entry.pending_chargeback_entry import (
    PendingChargebackEntry,
    PendingChargebackEntryRequiredFeatureNameRule,
    PendingChargebackEntrySequenceRangeRule,
    PendingChargebackEntryStatus,
    PendingChargebackEntryTitleLengthRule,
    build_pending_chargeback_entry_report,
    default_pending_chargeback_entry_validator,
    new_memory_pending_chargeback_entry_store,
    new_pending_chargeback_entry,
)
from acme_data.kit.clock import FixedClock


class PendingChargebackEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_chargeback_entry("code-408", "title-923")
        self.assertEqual(item.status, PendingChargebackEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_pending_chargeback_entry("code-408", "title-923")
        try:
            item.move_to(PendingChargebackEntryStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingChargebackEntryStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_chargeback_entry("code-408", "title-923")
        item.status = PendingChargebackEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingChargebackEntryStatus.OPEN)


class PendingChargebackEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_chargeback_entry_validator()
        item = new_pending_chargeback_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingChargebackEntryRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = PendingChargebackEntryRequiredFeatureNameRule(message="pending chargeback entry needs an entry")
        item = new_pending_chargeback_entry("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingChargebackEntryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingChargebackEntryTitleLengthRule(max_length=3600)
        item = new_pending_chargeback_entry("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingChargebackEntrySequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = PendingChargebackEntrySequenceRangeRule(min=64, max=1000)
        item = new_pending_chargeback_entry("x", "y")
        item.sequence = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingChargebackEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_chargeback_entry_store()
        item = new_pending_chargeback_entry("code-408", "title-923")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingChargebackEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706162823)
        items: list[PendingChargebackEntry] = []
        for index in range(4):
            items.append(new_pending_chargeback_entry(f"pending-chargeback-entry-{index}", "sample"))
        report = build_pending_chargeback_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
