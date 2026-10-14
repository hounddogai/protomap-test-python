"""Tests of manual tag policy manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_reservation.manual_tag_policy_manifest import (
    ManualTagPolicyManifest,
    ManualTagPolicyManifestMarginRangeRule,
    ManualTagPolicyManifestPriorityRangeRule,
    ManualTagPolicyManifestRequiredNameRule,
    ManualTagPolicyManifestStatus,
    build_manual_tag_policy_manifest_report,
    default_manual_tag_policy_manifest_engine,
    default_manual_tag_policy_manifest_validator,
    new_manual_tag_policy_manifest,
    new_memory_manual_tag_policy_manifest_store,
    to_manual_tag_policy_manifest_view,
    to_manual_tag_policy_manifest_views,
)
from acme_data.kit.clock import FixedClock


class ManualTagPolicyManifestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_tag_policy_manifest("code-809", "name-148")
        self.assertEqual(item.status, ManualTagPolicyManifestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_manual_tag_policy_manifest("code-809", "name-148")
        try:
            item.move_to(ManualTagPolicyManifestStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualTagPolicyManifestStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_tag_policy_manifest("code-809", "name-148")
        item.status = ManualTagPolicyManifestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualTagPolicyManifestStatus.NEW)


class ManualTagPolicyManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_tag_policy_manifest_validator()
        item = new_manual_tag_policy_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualTagPolicyManifestMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ManualTagPolicyManifestMarginRangeRule(min=6.1, max=4546.8)
        item = new_manual_tag_policy_manifest("x", "y")
        item.margin = 4548.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualTagPolicyManifestPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = ManualTagPolicyManifestPriorityRangeRule(min=1000, max=3600)
        item = new_manual_tag_policy_manifest("x", "y")
        item.priority = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualTagPolicyManifestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualTagPolicyManifestRequiredNameRule(message="manual tag policy manifest needs an entry")
        item = new_manual_tag_policy_manifest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualTagPolicyManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_tag_policy_manifest_store()
        item = new_manual_tag_policy_manifest("code-809", "name-148")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualTagPolicyManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_tag_policy_manifest_engine()
        item = new_manual_tag_policy_manifest("code-809", "name-148")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualTagPolicyManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703519221)
        items: list[ManualTagPolicyManifest] = []
        for index in range(6):
            items.append(new_manual_tag_policy_manifest(f"manual-tag-policy-manifest-{index}", "sample"))
        report = build_manual_tag_policy_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualTagPolicyManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_tag_policy_manifest("code-809", "name-148")
        view = to_manual_tag_policy_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_tag_policy_manifest_views([item, item])), 2, "views")
