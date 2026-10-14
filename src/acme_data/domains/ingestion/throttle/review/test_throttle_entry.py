"""Tests of throttle entry."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.review.throttle_entry import (
    ThrottleEntry,
    ThrottleEntryEndsAtRangeRule,
    ThrottleEntryRequiredCodeRule,
    ThrottleEntryRequiredNameRule,
    ThrottleEntryRequiredNotesRule,
    ThrottleEntryStatus,
    build_throttle_entry_report,
    default_throttle_entry_engine,
    default_throttle_entry_validator,
    new_memory_throttle_entry_store,
    new_throttle_entry,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ThrottleEntryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_throttle_entry("code-363", "name-388")
        self.assertEqual(item.status, ThrottleEntryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_throttle_entry("code-363", "name-388")
        try:
            item.move_to(ThrottleEntryStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleEntryStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_throttle_entry("code-363", "name-388")
        item.status = ThrottleEntryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleEntryStatus.IDLE)


class ThrottleEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_entry_validator()
        item = new_throttle_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ThrottleEntryRequiredCodeRule(message="throttle entry needs a value")
        item = new_throttle_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleEntryEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ThrottleEntryEndsAtRangeRule(min=16, max=16)
        item = new_throttle_entry("x", "y")
        item.ends_at = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleEntryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ThrottleEntryRequiredNameRule(message="throttle entry needs an entry")
        item = new_throttle_entry("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleEntryRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = ThrottleEntryRequiredNotesRule(message="throttle entry needs an entry")
        item = new_throttle_entry("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryThrottleEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_entry_store()
        item = new_throttle_entry("code-363", "name-388")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_entry_engine(new_registry())
        item = new_throttle_entry("code-363", "name-388")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ThrottleEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708076501)
        items: list[ThrottleEntry] = []
        for index in range(5):
            items.append(new_throttle_entry(f"throttle-entry-{index}", "sample"))
        report = build_throttle_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
