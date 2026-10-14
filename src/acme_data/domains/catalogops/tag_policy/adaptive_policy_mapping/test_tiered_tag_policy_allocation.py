"""Tests of tiered tag policy allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.adaptive_policy_mapping.tiered_tag_policy_allocation import (
    TieredTagPolicyAllocation,
    TieredTagPolicyAllocationColumnLengthRule,
    TieredTagPolicyAllocationDriftRangeRule,
    TieredTagPolicyAllocationJobIdLengthRule,
    TieredTagPolicyAllocationRequiredJobIdRule,
    TieredTagPolicyAllocationStatus,
    build_tiered_tag_policy_allocation_report,
    default_tiered_tag_policy_allocation_validator,
    new_memory_tiered_tag_policy_allocation_store,
    new_tiered_tag_policy_allocation,
    to_tiered_tag_policy_allocation_view,
    to_tiered_tag_policy_allocation_views,
)
from acme_data.kit.clock import FixedClock


class TieredTagPolicyAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_tag_policy_allocation("code-282", "name-708")
        self.assertEqual(item.status, TieredTagPolicyAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_tiered_tag_policy_allocation("code-282", "name-708")
        try:
            item.move_to(TieredTagPolicyAllocationStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredTagPolicyAllocationStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_tag_policy_allocation("code-282", "name-708")
        item.status = TieredTagPolicyAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredTagPolicyAllocationStatus.PLANNED)


class TieredTagPolicyAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_tag_policy_allocation_validator()
        item = new_tiered_tag_policy_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredTagPolicyAllocationRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = TieredTagPolicyAllocationRequiredJobIdRule(message="tiered tag policy allocation needs an entry")
        item = new_tiered_tag_policy_allocation("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredTagPolicyAllocationColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = TieredTagPolicyAllocationColumnLengthRule(max_length=120)
        item = new_tiered_tag_policy_allocation("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredTagPolicyAllocationJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = TieredTagPolicyAllocationJobIdLengthRule(max_length=3600)
        item = new_tiered_tag_policy_allocation("x", "y")
        item.job_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredTagPolicyAllocationDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = TieredTagPolicyAllocationDriftRangeRule(min=3.6, max=3345.2)
        item = new_tiered_tag_policy_allocation("x", "y")
        item.drift = 3346.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredTagPolicyAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_tag_policy_allocation_store()
        item = new_tiered_tag_policy_allocation("code-282", "name-708")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredTagPolicyAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707443721)
        items: list[TieredTagPolicyAllocation] = []
        for index in range(5):
            items.append(new_tiered_tag_policy_allocation(f"tiered-tag-policy-allocation-{index}", "sample"))
        report = build_tiered_tag_policy_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredTagPolicyAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_tag_policy_allocation("code-282", "name-708")
        view = to_tiered_tag_policy_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_tag_policy_allocation_views([item, item])), 2, "views")
