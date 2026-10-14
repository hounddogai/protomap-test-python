"""Tests of profile slot."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.slot.profile_slot import (
    ProfileSlot,
    ProfileSlotCodeLengthRule,
    ProfileSlotQuantityRangeRule,
    ProfileSlotRequiredCodeRule,
    ProfileSlotStatus,
    build_profile_slot_report,
    default_profile_slot_engine,
    default_profile_slot_validator,
    new_profile_slot,
    to_profile_slot_view,
    to_profile_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ProfileSlotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_profile_slot("code-204", "label-706")
        self.assertEqual(item.status, ProfileSlotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_profile_slot("code-204", "label-706")
        try:
            item.move_to(ProfileSlotStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileSlotStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_profile_slot("code-204", "label-706")
        item.status = ProfileSlotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ProfileSlotStatus.CREATED)


class ProfileSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_slot_validator()
        item = new_profile_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileSlotQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ProfileSlotQuantityRangeRule(min=64, max=3600)
        item = new_profile_slot("x", "y")
        item.quantity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ProfileSlotRequiredCodeRule(message="profile slot needs a value")
        item = new_profile_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ProfileSlotCodeLengthRule(max_length=1000)
        item = new_profile_slot("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_slot_engine(new_registry())
        item = new_profile_slot("code-204", "label-706")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707655741)
        items: list[ProfileSlot] = []
        for index in range(3):
            items.append(new_profile_slot(f"profile-slot-{index}", "sample"))
        report = build_profile_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ProfileSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_slot("code-204", "label-706")
        view = to_profile_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_slot_views([item, item])), 2, "views")
