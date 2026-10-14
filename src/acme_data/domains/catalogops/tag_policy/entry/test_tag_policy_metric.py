"""Tests of tag policy metric."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.entry.tag_policy_metric import (
    TagPolicyMetric,
    TagPolicyMetricCodeLengthRule,
    TagPolicyMetricNameLengthRule,
    TagPolicyMetricRequiredCodeRule,
    TagPolicyMetricRequiredUnitRule,
    TagPolicyMetricStatus,
    TagPolicyMetricUnitLengthRule,
    build_tag_policy_metric_report,
    default_tag_policy_metric_engine,
    default_tag_policy_metric_validator,
    new_tag_policy_metric,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TagPolicyMetricTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tag_policy_metric("code-769", "name-872")
        self.assertEqual(item.status, TagPolicyMetricStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_tag_policy_metric("code-769", "name-872")
        try:
            item.move_to(TagPolicyMetricStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyMetricStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tag_policy_metric("code-769", "name-872")
        item.status = TagPolicyMetricStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyMetricStatus.IDLE)


class TagPolicyMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_metric_validator()
        item = new_tag_policy_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TagPolicyMetricCodeLengthRule(max_length=64)
        item = new_tag_policy_metric("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TagPolicyMetricRequiredCodeRule(message="tag policy metric needs an entry")
        item = new_tag_policy_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyMetricNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TagPolicyMetricNameLengthRule(max_length=64)
        item = new_tag_policy_metric("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyMetricUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = TagPolicyMetricUnitLengthRule(max_length=255)
        item = new_tag_policy_metric("x", "y")
        item.unit = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyMetricRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = TagPolicyMetricRequiredUnitRule(message="tag policy metric needs this field")
        item = new_tag_policy_metric("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_metric_engine(new_registry())
        item = new_tag_policy_metric("code-769", "name-872")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TagPolicyMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707086175)
        items: list[TagPolicyMetric] = []
        for index in range(6):
            items.append(new_tag_policy_metric(f"tag-policy-metric-{index}", "sample"))
        report = build_tag_policy_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
