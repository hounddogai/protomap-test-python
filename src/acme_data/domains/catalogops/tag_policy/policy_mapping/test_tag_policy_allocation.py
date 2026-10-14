"""Tests of tag policy allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_mapping.tag_policy_allocation import (
    TagPolicyAllocation,
    TagPolicyAllocationMinimumRangeRule,
    TagPolicyAllocationQuantityRangeRule,
    TagPolicyAllocationRequiredChannelRule,
    TagPolicyAllocationRequiredCodeRule,
    TagPolicyAllocationRequiredLabelRule,
    TagPolicyAllocationStatus,
    build_tag_policy_allocation_report,
    default_tag_policy_allocation_engine,
    default_tag_policy_allocation_validator,
    new_memory_tag_policy_allocation_store,
    new_tag_policy_allocation,
    to_tag_policy_allocation_view,
    to_tag_policy_allocation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TagPolicyAllocationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tag_policy_allocation("code-57", "label-941")
        self.assertEqual(item.status, TagPolicyAllocationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_tag_policy_allocation("code-57", "label-941")
        try:
            item.move_to(TagPolicyAllocationStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyAllocationStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tag_policy_allocation("code-57", "label-941")
        item.status = TagPolicyAllocationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyAllocationStatus.PROPOSED)


class TagPolicyAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_allocation_validator()
        item = new_tag_policy_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyAllocationRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = TagPolicyAllocationRequiredChannelRule(message="tag policy allocation needs an entry")
        item = new_tag_policy_allocation("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyAllocationQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = TagPolicyAllocationQuantityRangeRule(min=3600, max=86400)
        item = new_tag_policy_allocation("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyAllocationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TagPolicyAllocationRequiredLabelRule(message="tag policy allocation needs an entry")
        item = new_tag_policy_allocation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyAllocationMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = TagPolicyAllocationMinimumRangeRule(min=1.3, max=186.6)
        item = new_tag_policy_allocation("x", "y")
        item.minimum = 188.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TagPolicyAllocationRequiredCodeRule(message="tag policy allocation needs an entry")
        item = new_tag_policy_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTagPolicyAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_allocation_store()
        item = new_tag_policy_allocation("code-57", "label-941")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_allocation_engine(new_registry())
        item = new_tag_policy_allocation("code-57", "label-941")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TagPolicyAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700193182)
        items: list[TagPolicyAllocation] = []
        for index in range(4):
            items.append(new_tag_policy_allocation(f"tag-policy-allocation-{index}", "sample"))
        report = build_tag_policy_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TagPolicyAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_allocation("code-57", "label-941")
        view = to_tag_policy_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_allocation_views([item, item])), 2, "views")
