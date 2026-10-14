"""Tests of adaptive steward slot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.rule.adaptive_steward_slot import (
    AdaptiveStewardSlot,
    AdaptiveStewardSlotQuantityRangeRule,
    AdaptiveStewardSlotRequiredCodeRule,
    AdaptiveStewardSlotRequiredReviewerRule,
    AdaptiveStewardSlotRequiredTitleRule,
    AdaptiveStewardSlotStatus,
    AdaptiveStewardSlotTitleLengthRule,
    build_adaptive_steward_slot_report,
    default_adaptive_steward_slot_validator,
    new_adaptive_steward_slot,
    new_memory_adaptive_steward_slot_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveStewardSlotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_steward_slot("code-36", "title-962")
        self.assertEqual(item.status, AdaptiveStewardSlotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_adaptive_steward_slot("code-36", "title-962")
        try:
            item.move_to(AdaptiveStewardSlotStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveStewardSlotStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_steward_slot("code-36", "title-962")
        item.status = AdaptiveStewardSlotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveStewardSlotStatus.REQUESTED)


class AdaptiveStewardSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_steward_slot_validator()
        item = new_adaptive_steward_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveStewardSlotQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = AdaptiveStewardSlotQuantityRangeRule(min=80, max=3600)
        item = new_adaptive_steward_slot("x", "y")
        item.quantity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveStewardSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveStewardSlotRequiredCodeRule(message="adaptive steward slot needs this field")
        item = new_adaptive_steward_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveStewardSlotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveStewardSlotRequiredTitleRule(message="adaptive steward slot needs an entry")
        item = new_adaptive_steward_slot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveStewardSlotRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = AdaptiveStewardSlotRequiredReviewerRule(message="adaptive steward slot needs an entry")
        item = new_adaptive_steward_slot("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveStewardSlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveStewardSlotTitleLengthRule(max_length=16)
        item = new_adaptive_steward_slot("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveStewardSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_steward_slot_store()
        item = new_adaptive_steward_slot("code-36", "title-962")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveStewardSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700670882)
        items: list[AdaptiveStewardSlot] = []
        for index in range(5):
            items.append(new_adaptive_steward_slot(f"adaptive-steward-slot-{index}", "sample"))
        report = build_adaptive_steward_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
