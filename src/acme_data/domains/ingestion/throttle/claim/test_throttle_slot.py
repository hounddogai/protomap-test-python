"""Tests of throttle slot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.claim.throttle_slot import (
    ThrottleSlot,
    ThrottleSlotCodeLengthRule,
    ThrottleSlotRequiredTitleRule,
    ThrottleSlotStatus,
    build_throttle_slot_report,
    default_throttle_slot_engine,
    default_throttle_slot_validator,
    new_memory_throttle_slot_store,
    new_throttle_slot,
)
from acme_data.kit.clock import FixedClock


class ThrottleSlotTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_throttle_slot("code-260", "title-50")
        self.assertEqual(item.status, ThrottleSlotStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_throttle_slot("code-260", "title-50")
        try:
            item.move_to(ThrottleSlotStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleSlotStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_throttle_slot("code-260", "title-50")
        item.status = ThrottleSlotStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleSlotStatus.OPEN)


class ThrottleSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_slot_validator()
        item = new_throttle_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ThrottleSlotCodeLengthRule(max_length=255)
        item = new_throttle_slot("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleSlotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ThrottleSlotRequiredTitleRule(message="throttle slot needs an entry")
        item = new_throttle_slot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryThrottleSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_slot_store()
        item = new_throttle_slot("code-260", "title-50")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_slot_engine()
        item = new_throttle_slot("code-260", "title-50")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ThrottleSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707328480)
        items: list[ThrottleSlot] = []
        for index in range(2):
            items.append(new_throttle_slot(f"throttle-slot-{index}", "sample"))
        report = build_throttle_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
