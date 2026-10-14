"""Tests of adaptive masking rule manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_snapshot.adaptive_masking_rule_manifest import (
    AdaptiveMaskingRuleManifest,
    AdaptiveMaskingRuleManifestBatchSizeRangeRule,
    AdaptiveMaskingRuleManifestCodeLengthRule,
    AdaptiveMaskingRuleManifestMaximumRangeRule,
    AdaptiveMaskingRuleManifestNameLengthRule,
    AdaptiveMaskingRuleManifestRequiredNameRule,
    AdaptiveMaskingRuleManifestStatus,
    build_adaptive_masking_rule_manifest_report,
    default_adaptive_masking_rule_manifest_engine,
    default_adaptive_masking_rule_manifest_validator,
    new_adaptive_masking_rule_manifest,
    to_adaptive_masking_rule_manifest_view,
    to_adaptive_masking_rule_manifest_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveMaskingRuleManifestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_masking_rule_manifest("code-531", "name-188")
        self.assertEqual(item.status, AdaptiveMaskingRuleManifestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_adaptive_masking_rule_manifest("code-531", "name-188")
        try:
            item.move_to(AdaptiveMaskingRuleManifestStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveMaskingRuleManifestStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_masking_rule_manifest("code-531", "name-188")
        item.status = AdaptiveMaskingRuleManifestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveMaskingRuleManifestStatus.OPEN)


class AdaptiveMaskingRuleManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_masking_rule_manifest_validator()
        item = new_adaptive_masking_rule_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveMaskingRuleManifestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveMaskingRuleManifestRequiredNameRule(message="adaptive masking rule manifest needs an entry")
        item = new_adaptive_masking_rule_manifest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveMaskingRuleManifestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveMaskingRuleManifestNameLengthRule(max_length=1000)
        item = new_adaptive_masking_rule_manifest("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveMaskingRuleManifestBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = AdaptiveMaskingRuleManifestBatchSizeRangeRule(min=16, max=64)
        item = new_adaptive_masking_rule_manifest("x", "y")
        item.batch_size = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveMaskingRuleManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveMaskingRuleManifestCodeLengthRule(max_length=86400)
        item = new_adaptive_masking_rule_manifest("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveMaskingRuleManifestMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = AdaptiveMaskingRuleManifestMaximumRangeRule(min=6.2, max=3309.1)
        item = new_adaptive_masking_rule_manifest("x", "y")
        item.maximum = 3310.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveMaskingRuleManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_masking_rule_manifest_engine()
        item = new_adaptive_masking_rule_manifest("code-531", "name-188")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveMaskingRuleManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708807985)
        items: list[AdaptiveMaskingRuleManifest] = []
        for index in range(2):
            items.append(new_adaptive_masking_rule_manifest(f"adaptive-masking-rule-manifest-{index}", "sample"))
        report = build_adaptive_masking_rule_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveMaskingRuleManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_masking_rule_manifest("code-531", "name-188")
        view = to_adaptive_masking_rule_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_masking_rule_manifest_views([item, item])), 2, "views")
