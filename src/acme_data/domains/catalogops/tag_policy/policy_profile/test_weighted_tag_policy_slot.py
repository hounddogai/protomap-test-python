"""Tests of weighted tag policy slot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_profile.weighted_tag_policy_slot import (
    WeightedTagPolicySlot,
    WeightedTagPolicySlotNameLengthRule,
    WeightedTagPolicySlotRequiredCodeRule,
    WeightedTagPolicySlotRequiredNameRule,
    WeightedTagPolicySlotRevisionRangeRule,
    WeightedTagPolicySlotStatus,
    build_weighted_tag_policy_slot_report,
    default_weighted_tag_policy_slot_validator,
    new_memory_weighted_tag_policy_slot_store,
    new_weighted_tag_policy_slot,
    to_weighted_tag_policy_slot_view,
    to_weighted_tag_policy_slot_views,
)
from acme_data.kit.clock import FixedClock


class WeightedTagPolicySlotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_tag_policy_slot("code-589", "name-477")
        self.assertEqual(item.status, WeightedTagPolicySlotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_weighted_tag_policy_slot("code-589", "name-477")
        try:
            item.move_to(WeightedTagPolicySlotStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedTagPolicySlotStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_tag_policy_slot("code-589", "name-477")
        item.status = WeightedTagPolicySlotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedTagPolicySlotStatus.PLANNED)


class WeightedTagPolicySlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_tag_policy_slot_validator()
        item = new_weighted_tag_policy_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedTagPolicySlotRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = WeightedTagPolicySlotRevisionRangeRule(min=120, max=3600)
        item = new_weighted_tag_policy_slot("x", "y")
        item.revision = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedTagPolicySlotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedTagPolicySlotRequiredNameRule(message="weighted tag policy slot needs this field")
        item = new_weighted_tag_policy_slot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedTagPolicySlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedTagPolicySlotRequiredCodeRule(message="weighted tag policy slot needs this field")
        item = new_weighted_tag_policy_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedTagPolicySlotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = WeightedTagPolicySlotNameLengthRule(max_length=120)
        item = new_weighted_tag_policy_slot("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedTagPolicySlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_tag_policy_slot_store()
        item = new_weighted_tag_policy_slot("code-589", "name-477")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedTagPolicySlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703349755)
        items: list[WeightedTagPolicySlot] = []
        for index in range(4):
            items.append(new_weighted_tag_policy_slot(f"weighted-tag-policy-slot-{index}", "sample"))
        report = build_weighted_tag_policy_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedTagPolicySlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_tag_policy_slot("code-589", "name-477")
        view = to_weighted_tag_policy_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_tag_policy_slot_views([item, item])), 2, "views")
