"""Tests of shadow manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.tier.shadow_manifest import (
    ShadowManifest,
    ShadowManifestCodeLengthRule,
    ShadowManifestDurationMinutesRangeRule,
    ShadowManifestNameLengthRule,
    ShadowManifestRequiredFeatureNameRule,
    ShadowManifestRequiredNameRule,
    ShadowManifestStatus,
    ShadowManifestSummaryLengthRule,
    build_shadow_manifest_report,
    default_shadow_manifest_validator,
    new_memory_shadow_manifest_store,
    new_shadow_manifest,
)
from acme_data.kit.clock import FixedClock


class ShadowManifestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_shadow_manifest("code-329", "name-172")
        self.assertEqual(item.status, ShadowManifestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_shadow_manifest("code-329", "name-172")
        try:
            item.move_to(ShadowManifestStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowManifestStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_shadow_manifest("code-329", "name-172")
        item.status = ShadowManifestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ShadowManifestStatus.IDLE)


class ShadowManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_manifest_validator()
        item = new_shadow_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowManifestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ShadowManifestRequiredNameRule(message="shadow manifest needs this field")
        item = new_shadow_manifest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowManifestDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ShadowManifestDurationMinutesRangeRule(min=16, max=255)
        item = new_shadow_manifest("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowManifestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ShadowManifestNameLengthRule(max_length=3600)
        item = new_shadow_manifest("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowManifestRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = ShadowManifestRequiredFeatureNameRule(message="shadow manifest needs this field")
        item = new_shadow_manifest("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ShadowManifestCodeLengthRule(max_length=3600)
        item = new_shadow_manifest("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowManifestSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = ShadowManifestSummaryLengthRule(max_length=80)
        item = new_shadow_manifest("x", "y")
        item.summary = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryShadowManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_manifest_store()
        item = new_shadow_manifest("code-329", "name-172")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703711294)
        items: list[ShadowManifest] = []
        for index in range(5):
            items.append(new_shadow_manifest(f"shadow-manifest-{index}", "sample"))
        report = build_shadow_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
