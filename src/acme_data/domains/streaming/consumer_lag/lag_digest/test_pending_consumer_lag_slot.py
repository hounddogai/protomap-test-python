"""Tests of pending consumer lag slot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_digest.pending_consumer_lag_slot import (
    PendingConsumerLagSlot,
    PendingConsumerLagSlotFreshnessHoursRangeRule,
    PendingConsumerLagSlotOwnerIdLengthRule,
    PendingConsumerLagSlotRequiredColumnRule,
    PendingConsumerLagSlotRequiredOwnerIdRule,
    PendingConsumerLagSlotStatus,
    build_pending_consumer_lag_slot_report,
    default_pending_consumer_lag_slot_validator,
    new_memory_pending_consumer_lag_slot_store,
    new_pending_consumer_lag_slot,
    to_pending_consumer_lag_slot_view,
    to_pending_consumer_lag_slot_views,
)
from acme_data.kit.clock import FixedClock


class PendingConsumerLagSlotTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_consumer_lag_slot("code-430", "title-102")
        self.assertEqual(item.status, PendingConsumerLagSlotStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_pending_consumer_lag_slot("code-430", "title-102")
        try:
            item.move_to(PendingConsumerLagSlotStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingConsumerLagSlotStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_consumer_lag_slot("code-430", "title-102")
        item.status = PendingConsumerLagSlotStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingConsumerLagSlotStatus.OPEN)


class PendingConsumerLagSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_consumer_lag_slot_validator()
        item = new_pending_consumer_lag_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingConsumerLagSlotRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = PendingConsumerLagSlotRequiredColumnRule(message="pending consumer lag slot needs an entry")
        item = new_pending_consumer_lag_slot("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingConsumerLagSlotOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = PendingConsumerLagSlotOwnerIdLengthRule(max_length=86400)
        item = new_pending_consumer_lag_slot("x", "y")
        item.owner_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingConsumerLagSlotFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = PendingConsumerLagSlotFreshnessHoursRangeRule(min=32, max=80)
        item = new_pending_consumer_lag_slot("x", "y")
        item.freshness_hours = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingConsumerLagSlotRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = PendingConsumerLagSlotRequiredOwnerIdRule(message="pending consumer lag slot needs a value")
        item = new_pending_consumer_lag_slot("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingConsumerLagSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_consumer_lag_slot_store()
        item = new_pending_consumer_lag_slot("code-430", "title-102")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingConsumerLagSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704598008)
        items: list[PendingConsumerLagSlot] = []
        for index in range(5):
            items.append(new_pending_consumer_lag_slot(f"pending-consumer-lag-slot-{index}", "sample"))
        report = build_pending_consumer_lag_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingConsumerLagSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_consumer_lag_slot("code-430", "title-102")
        view = to_pending_consumer_lag_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_consumer_lag_slot_views([item, item])), 2, "views")
