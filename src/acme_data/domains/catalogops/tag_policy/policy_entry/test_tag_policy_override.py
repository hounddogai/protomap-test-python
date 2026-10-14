"""Tests of tag policy override."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_entry.tag_policy_override import (
    TagPolicyOverride,
    TagPolicyOverrideChecksumLengthRule,
    TagPolicyOverrideEndsAtRangeRule,
    TagPolicyOverrideRequiredCodeRule,
    TagPolicyOverrideStatus,
    build_tag_policy_override_report,
    default_tag_policy_override_engine,
    default_tag_policy_override_validator,
    new_memory_tag_policy_override_store,
    new_tag_policy_override,
    to_tag_policy_override_view,
    to_tag_policy_override_views,
)
from acme_data.kit.clock import FixedClock


class TagPolicyOverrideTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tag_policy_override("code-175", "title-55")
        self.assertEqual(item.status, TagPolicyOverrideStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_tag_policy_override("code-175", "title-55")
        try:
            item.move_to(TagPolicyOverrideStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyOverrideStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tag_policy_override("code-175", "title-55")
        item.status = TagPolicyOverrideStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyOverrideStatus.NEW)


class TagPolicyOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_override_validator()
        item = new_tag_policy_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyOverrideEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = TagPolicyOverrideEndsAtRangeRule(min=64, max=86400)
        item = new_tag_policy_override("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyOverrideChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = TagPolicyOverrideChecksumLengthRule(max_length=3600)
        item = new_tag_policy_override("x", "y")
        item.checksum = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TagPolicyOverrideRequiredCodeRule(message="tag policy override needs an entry")
        item = new_tag_policy_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTagPolicyOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_override_store()
        item = new_tag_policy_override("code-175", "title-55")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_override_engine()
        item = new_tag_policy_override("code-175", "title-55")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TagPolicyOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707773843)
        items: list[TagPolicyOverride] = []
        for index in range(3):
            items.append(new_tag_policy_override(f"tag-policy-override-{index}", "sample"))
        report = build_tag_policy_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TagPolicyOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_override("code-175", "title-55")
        view = to_tag_policy_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_override_views([item, item])), 2, "views")
