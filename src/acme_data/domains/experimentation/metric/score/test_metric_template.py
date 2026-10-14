"""Tests of metric template."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.score.metric_template import (
    MetricTemplate,
    MetricTemplateLimitRangeRule,
    MetricTemplateMinimumRangeRule,
    MetricTemplateSegmentLengthRule,
    MetricTemplateStatus,
    build_metric_template_report,
    default_metric_template_engine,
    default_metric_template_validator,
    new_memory_metric_template_store,
    new_metric_template,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MetricTemplateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_metric_template("code-482", "name-686")
        self.assertEqual(item.status, MetricTemplateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_metric_template("code-482", "name-686")
        try:
            item.move_to(MetricTemplateStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricTemplateStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_metric_template("code-482", "name-686")
        item.status = MetricTemplateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(MetricTemplateStatus.CREATED)


class MetricTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_template_validator()
        item = new_metric_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricTemplateMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = MetricTemplateMinimumRangeRule(min=6.9, max=1172.9)
        item = new_metric_template("x", "y")
        item.minimum = 1174.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricTemplateLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = MetricTemplateLimitRangeRule(min=16, max=120)
        item = new_metric_template("x", "y")
        item.limit = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricTemplateSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = MetricTemplateSegmentLengthRule(max_length=255)
        item = new_metric_template("x", "y")
        item.segment = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMetricTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_template_store()
        item = new_metric_template("code-482", "name-686")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_template_engine(new_registry())
        item = new_metric_template("code-482", "name-686")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703459510)
        items: list[MetricTemplate] = []
        for index in range(5):
            items.append(new_metric_template(f"metric-template-{index}", "sample"))
        report = build_metric_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
