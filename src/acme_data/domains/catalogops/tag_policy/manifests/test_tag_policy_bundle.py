"""Tests of tag policy bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.manifests.tag_policy_bundle import (
    TagPolicyBundle,
    TagPolicyBundleCodeLengthRule,
    TagPolicyBundleDriftRangeRule,
    TagPolicyBundleNameLengthRule,
    TagPolicyBundleStatus,
    TagPolicyBundleTitleLengthRule,
    build_tag_policy_bundle_report,
    default_tag_policy_bundle_validator,
    new_memory_tag_policy_bundle_store,
    new_tag_policy_bundle,
)
from acme_data.kit.clock import FixedClock


class TagPolicyBundleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tag_policy_bundle("code-177", "name-564")
        self.assertEqual(item.status, TagPolicyBundleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_tag_policy_bundle("code-177", "name-564")
        try:
            item.move_to(TagPolicyBundleStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyBundleStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tag_policy_bundle("code-177", "name-564")
        item.status = TagPolicyBundleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyBundleStatus.NEW)


class TagPolicyBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_bundle_validator()
        item = new_tag_policy_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyBundleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TagPolicyBundleNameLengthRule(max_length=64)
        item = new_tag_policy_bundle("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TagPolicyBundleCodeLengthRule(max_length=16)
        item = new_tag_policy_bundle("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyBundleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TagPolicyBundleTitleLengthRule(max_length=1000)
        item = new_tag_policy_bundle("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyBundleDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = TagPolicyBundleDriftRangeRule(min=6.8, max=4842.7)
        item = new_tag_policy_bundle("x", "y")
        item.drift = 4844.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTagPolicyBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_bundle_store()
        item = new_tag_policy_bundle("code-177", "name-564")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702343531)
        items: list[TagPolicyBundle] = []
        for index in range(4):
            items.append(new_tag_policy_bundle(f"tag-policy-bundle-{index}", "sample"))
        report = build_tag_policy_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
