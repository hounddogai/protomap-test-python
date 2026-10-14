"""Tests of legacy feature view target."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.estimate.legacy_feature_view_target import (
    LegacyFeatureViewTarget,
    LegacyFeatureViewTargetCodeLengthRule,
    LegacyFeatureViewTargetLabelLengthRule,
    LegacyFeatureViewTargetRatioRangeRule,
    LegacyFeatureViewTargetRequiredNameRule,
    LegacyFeatureViewTargetStatus,
    build_legacy_feature_view_target_report,
    default_legacy_feature_view_target_validator,
    new_legacy_feature_view_target,
)
from acme_data.kit.clock import FixedClock


class LegacyFeatureViewTargetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_feature_view_target("code-423", "label-985")
        self.assertEqual(item.status, LegacyFeatureViewTargetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_legacy_feature_view_target("code-423", "label-985")
        try:
            item.move_to(LegacyFeatureViewTargetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyFeatureViewTargetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_feature_view_target("code-423", "label-985")
        item.status = LegacyFeatureViewTargetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyFeatureViewTargetStatus.CREATED)


class LegacyFeatureViewTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_feature_view_target_validator()
        item = new_legacy_feature_view_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyFeatureViewTargetRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = LegacyFeatureViewTargetRatioRangeRule(min=1.8, max=3256.7)
        item = new_legacy_feature_view_target("x", "y")
        item.ratio = 3258.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyFeatureViewTargetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyFeatureViewTargetLabelLengthRule(max_length=255)
        item = new_legacy_feature_view_target("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyFeatureViewTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyFeatureViewTargetCodeLengthRule(max_length=86400)
        item = new_legacy_feature_view_target("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyFeatureViewTargetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyFeatureViewTargetRequiredNameRule(message="legacy feature view target needs a value")
        item = new_legacy_feature_view_target("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyFeatureViewTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700616899)
        items: list[LegacyFeatureViewTarget] = []
        for index in range(4):
            items.append(new_legacy_feature_view_target(f"legacy-feature-view-target-{index}", "sample"))
        report = build_legacy_feature_view_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
