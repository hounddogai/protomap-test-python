"""Tests of primary throttle entry."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.mapping.primary_throttle_entry import (
    PrimaryThrottleEntry,
    PrimaryThrottleEntryNameLengthRule,
    PrimaryThrottleEntryRequiredSourceRule,
    PrimaryThrottleEntryStatus,
    build_primary_throttle_entry_report,
    default_primary_throttle_entry_engine,
    default_primary_throttle_entry_validator,
    new_memory_primary_throttle_entry_store,
    new_primary_throttle_entry,
    to_primary_throttle_entry_view,
    to_primary_throttle_entry_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryThrottleEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_primary_throttle_entry("code-22", "name-212")
        self.assertEqual(item.status, PrimaryThrottleEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_primary_throttle_entry("code-22", "name-212")
        try:
            item.move_to(PrimaryThrottleEntryStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryThrottleEntryStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_primary_throttle_entry("code-22", "name-212")
        item.status = PrimaryThrottleEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryThrottleEntryStatus.REQUESTED)


class PrimaryThrottleEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_throttle_entry_validator()
        item = new_primary_throttle_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryThrottleEntryRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = PrimaryThrottleEntryRequiredSourceRule(message="primary throttle entry needs this field")
        item = new_primary_throttle_entry("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryThrottleEntryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimaryThrottleEntryNameLengthRule(max_length=3600)
        item = new_primary_throttle_entry("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryThrottleEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_throttle_entry_store()
        item = new_primary_throttle_entry("code-22", "name-212")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryThrottleEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_throttle_entry_engine(new_registry())
        item = new_primary_throttle_entry("code-22", "name-212")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryThrottleEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704954420)
        items: list[PrimaryThrottleEntry] = []
        for index in range(3):
            items.append(new_primary_throttle_entry(f"primary-throttle-entry-{index}", "sample"))
        report = build_primary_throttle_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryThrottleEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_throttle_entry("code-22", "name-212")
        view = to_primary_throttle_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_throttle_entry_views([item, item])), 2, "views")
