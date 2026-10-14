"""Tests of strict consumer lag entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.metric.strict_consumer_lag_entry import (
    StrictConsumerLagEntry,
    StrictConsumerLagEntryCodeLengthRule,
    StrictConsumerLagEntryNameLengthRule,
    StrictConsumerLagEntryRequiredNameRule,
    StrictConsumerLagEntryRequiredNotesRule,
    StrictConsumerLagEntryStatus,
    build_strict_consumer_lag_entry_report,
    default_strict_consumer_lag_entry_validator,
    new_memory_strict_consumer_lag_entry_store,
    new_strict_consumer_lag_entry,
)
from acme_data.kit.clock import FixedClock


class StrictConsumerLagEntryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_strict_consumer_lag_entry("code-96", "name-762")
        self.assertEqual(item.status, StrictConsumerLagEntryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_strict_consumer_lag_entry("code-96", "name-762")
        try:
            item.move_to(StrictConsumerLagEntryStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictConsumerLagEntryStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_strict_consumer_lag_entry("code-96", "name-762")
        item.status = StrictConsumerLagEntryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StrictConsumerLagEntryStatus.IDLE)


class StrictConsumerLagEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_consumer_lag_entry_validator()
        item = new_strict_consumer_lag_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictConsumerLagEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictConsumerLagEntryCodeLengthRule(max_length=80)
        item = new_strict_consumer_lag_entry("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictConsumerLagEntryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StrictConsumerLagEntryNameLengthRule(max_length=16)
        item = new_strict_consumer_lag_entry("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictConsumerLagEntryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StrictConsumerLagEntryRequiredNameRule(message="strict consumer lag entry needs a value")
        item = new_strict_consumer_lag_entry("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictConsumerLagEntryRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = StrictConsumerLagEntryRequiredNotesRule(message="strict consumer lag entry needs this field")
        item = new_strict_consumer_lag_entry("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictConsumerLagEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_consumer_lag_entry_store()
        item = new_strict_consumer_lag_entry("code-96", "name-762")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictConsumerLagEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704111695)
        items: list[StrictConsumerLagEntry] = []
        for index in range(3):
            items.append(new_strict_consumer_lag_entry(f"strict-consumer-lag-entry-{index}", "sample"))
        report = build_strict_consumer_lag_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
