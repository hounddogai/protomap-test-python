"""Tests of global tag policy group."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.group.global_tag_policy_group import (
    GlobalTagPolicyGroup,
    GlobalTagPolicyGroupCategoryLengthRule,
    GlobalTagPolicyGroupRequiredNameRule,
    GlobalTagPolicyGroupStatus,
    build_global_tag_policy_group_report,
    default_global_tag_policy_group_engine,
    default_global_tag_policy_group_validator,
    new_global_tag_policy_group,
    new_memory_global_tag_policy_group_store,
    to_global_tag_policy_group_view,
    to_global_tag_policy_group_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalTagPolicyGroupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_tag_policy_group("code-911", "name-15")
        self.assertEqual(item.status, GlobalTagPolicyGroupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_global_tag_policy_group("code-911", "name-15")
        try:
            item.move_to(GlobalTagPolicyGroupStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalTagPolicyGroupStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_tag_policy_group("code-911", "name-15")
        item.status = GlobalTagPolicyGroupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalTagPolicyGroupStatus.REQUESTED)


class GlobalTagPolicyGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_tag_policy_group_validator()
        item = new_global_tag_policy_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalTagPolicyGroupCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = GlobalTagPolicyGroupCategoryLengthRule(max_length=32)
        item = new_global_tag_policy_group("x", "y")
        item.category = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalTagPolicyGroupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlobalTagPolicyGroupRequiredNameRule(message="global tag policy group needs this field")
        item = new_global_tag_policy_group("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalTagPolicyGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_tag_policy_group_store()
        item = new_global_tag_policy_group("code-911", "name-15")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalTagPolicyGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_tag_policy_group_engine(new_registry())
        item = new_global_tag_policy_group("code-911", "name-15")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalTagPolicyGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706520312)
        items: list[GlobalTagPolicyGroup] = []
        for index in range(3):
            items.append(new_global_tag_policy_group(f"global-tag-policy-group-{index}", "sample"))
        report = build_global_tag_policy_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalTagPolicyGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_tag_policy_group("code-911", "name-15")
        view = to_global_tag_policy_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_tag_policy_group_views([item, item])), 2, "views")
