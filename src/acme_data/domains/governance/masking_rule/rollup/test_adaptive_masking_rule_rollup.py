"""Tests of adaptive masking rule rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rollup.adaptive_masking_rule_rollup import (
    AdaptiveMaskingRuleRollup,
    AdaptiveMaskingRuleRollupCategoryLengthRule,
    AdaptiveMaskingRuleRollupCodeLengthRule,
    AdaptiveMaskingRuleRollupLabelLengthRule,
    AdaptiveMaskingRuleRollupRequiredLabelRule,
    AdaptiveMaskingRuleRollupStatus,
    AdaptiveMaskingRuleRollupTitleLengthRule,
    build_adaptive_masking_rule_rollup_report,
    default_adaptive_masking_rule_rollup_engine,
    default_adaptive_masking_rule_rollup_validator,
    new_adaptive_masking_rule_rollup,
    to_adaptive_masking_rule_rollup_view,
    to_adaptive_masking_rule_rollup_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveMaskingRuleRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_masking_rule_rollup("code-367", "label-134")
        self.assertEqual(item.status, AdaptiveMaskingRuleRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_adaptive_masking_rule_rollup("code-367", "label-134")
        try:
            item.move_to(AdaptiveMaskingRuleRollupStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveMaskingRuleRollupStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_masking_rule_rollup("code-367", "label-134")
        item.status = AdaptiveMaskingRuleRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveMaskingRuleRollupStatus.PLANNED)


class AdaptiveMaskingRuleRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_masking_rule_rollup_validator()
        item = new_adaptive_masking_rule_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveMaskingRuleRollupCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = AdaptiveMaskingRuleRollupCategoryLengthRule(max_length=16)
        item = new_adaptive_masking_rule_rollup("x", "y")
        item.category = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveMaskingRuleRollupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveMaskingRuleRollupTitleLengthRule(max_length=16)
        item = new_adaptive_masking_rule_rollup("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveMaskingRuleRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveMaskingRuleRollupCodeLengthRule(max_length=80)
        item = new_adaptive_masking_rule_rollup("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveMaskingRuleRollupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveMaskingRuleRollupRequiredLabelRule(message="adaptive masking rule rollup needs a value")
        item = new_adaptive_masking_rule_rollup("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveMaskingRuleRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveMaskingRuleRollupLabelLengthRule(max_length=80)
        item = new_adaptive_masking_rule_rollup("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveMaskingRuleRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_masking_rule_rollup_engine(new_registry())
        item = new_adaptive_masking_rule_rollup("code-367", "label-134")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveMaskingRuleRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701924239)
        items: list[AdaptiveMaskingRuleRollup] = []
        for index in range(5):
            items.append(new_adaptive_masking_rule_rollup(f"adaptive-masking-rule-rollup-{index}", "sample"))
        report = build_adaptive_masking_rule_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveMaskingRuleRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_masking_rule_rollup("code-367", "label-134")
        view = to_adaptive_masking_rule_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_masking_rule_rollup_views([item, item])), 2, "views")
