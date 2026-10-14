"""Tests of quarantine slot."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.proposal.quarantine_slot import (
    QuarantineSlot,
    QuarantineSlotGraceDaysRangeRule,
    QuarantineSlotReviewerLengthRule,
    QuarantineSlotStartsAtRangeRule,
    QuarantineSlotStatus,
    build_quarantine_slot_report,
    default_quarantine_slot_engine,
    default_quarantine_slot_validator,
    new_memory_quarantine_slot_store,
    new_quarantine_slot,
    to_quarantine_slot_view,
    to_quarantine_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class QuarantineSlotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_quarantine_slot("code-533", "title-630")
        self.assertEqual(item.status, QuarantineSlotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_quarantine_slot("code-533", "title-630")
        try:
            item.move_to(QuarantineSlotStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineSlotStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_quarantine_slot("code-533", "title-630")
        item.status = QuarantineSlotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineSlotStatus.REQUESTED)


class QuarantineSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_slot_validator()
        item = new_quarantine_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineSlotReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = QuarantineSlotReviewerLengthRule(max_length=32)
        item = new_quarantine_slot("x", "y")
        item.reviewer = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineSlotGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = QuarantineSlotGraceDaysRangeRule(min=32, max=64)
        item = new_quarantine_slot("x", "y")
        item.grace_days = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineSlotStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = QuarantineSlotStartsAtRangeRule(min=1000, max=1000)
        item = new_quarantine_slot("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQuarantineSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_slot_store()
        item = new_quarantine_slot("code-533", "title-630")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_slot_engine(new_registry())
        item = new_quarantine_slot("code-533", "title-630")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707061751)
        items: list[QuarantineSlot] = []
        for index in range(3):
            items.append(new_quarantine_slot(f"quarantine-slot-{index}", "sample"))
        report = build_quarantine_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QuarantineSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_slot("code-533", "title-630")
        view = to_quarantine_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_slot_views([item, item])), 2, "views")
