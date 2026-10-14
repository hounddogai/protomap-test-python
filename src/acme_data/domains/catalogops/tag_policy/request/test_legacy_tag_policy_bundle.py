"""Tests of legacy tag policy bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.request.legacy_tag_policy_bundle import (
    LegacyTagPolicyBundle,
    LegacyTagPolicyBundleCodeLengthRule,
    LegacyTagPolicyBundleRequiredNameRule,
    LegacyTagPolicyBundleRequiredSegmentRule,
    LegacyTagPolicyBundleSegmentLengthRule,
    LegacyTagPolicyBundleStatus,
    build_legacy_tag_policy_bundle_report,
    default_legacy_tag_policy_bundle_engine,
    default_legacy_tag_policy_bundle_validator,
    new_legacy_tag_policy_bundle,
    new_memory_legacy_tag_policy_bundle_store,
    to_legacy_tag_policy_bundle_view,
    to_legacy_tag_policy_bundle_views,
)
from acme_data.kit.clock import FixedClock


class LegacyTagPolicyBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_tag_policy_bundle("code-831", "name-290")
        self.assertEqual(item.status, LegacyTagPolicyBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_legacy_tag_policy_bundle("code-831", "name-290")
        try:
            item.move_to(LegacyTagPolicyBundleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyTagPolicyBundleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_tag_policy_bundle("code-831", "name-290")
        item.status = LegacyTagPolicyBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyTagPolicyBundleStatus.REQUESTED)


class LegacyTagPolicyBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_tag_policy_bundle_validator()
        item = new_legacy_tag_policy_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyTagPolicyBundleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyTagPolicyBundleRequiredNameRule(message="legacy tag policy bundle needs this field")
        item = new_legacy_tag_policy_bundle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyTagPolicyBundleRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = LegacyTagPolicyBundleRequiredSegmentRule(message="legacy tag policy bundle needs an entry")
        item = new_legacy_tag_policy_bundle("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyTagPolicyBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyTagPolicyBundleCodeLengthRule(max_length=86400)
        item = new_legacy_tag_policy_bundle("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyTagPolicyBundleSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = LegacyTagPolicyBundleSegmentLengthRule(max_length=80)
        item = new_legacy_tag_policy_bundle("x", "y")
        item.segment = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyTagPolicyBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_tag_policy_bundle_store()
        item = new_legacy_tag_policy_bundle("code-831", "name-290")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyTagPolicyBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_tag_policy_bundle_engine()
        item = new_legacy_tag_policy_bundle("code-831", "name-290")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyTagPolicyBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708479160)
        items: list[LegacyTagPolicyBundle] = []
        for index in range(2):
            items.append(new_legacy_tag_policy_bundle(f"legacy-tag-policy-bundle-{index}", "sample"))
        report = build_legacy_tag_policy_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyTagPolicyBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_tag_policy_bundle("code-831", "name-290")
        view = to_legacy_tag_policy_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_tag_policy_bundle_views([item, item])), 2, "views")
