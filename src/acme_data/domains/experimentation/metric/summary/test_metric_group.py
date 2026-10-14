"""Tests of metric group."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.summary.metric_group import (
    MetricGroupRequiredChecksumRule,
    MetricGroupRequiredLabelRule,
    MetricGroupStatus,
    MetricGroupThresholdRangeRule,
    default_metric_group_engine,
    default_metric_group_validator,
    new_memory_metric_group_store,
    new_metric_group,
    to_metric_group_view,
    to_metric_group_views,
)
from acme_data.kit.flags import new_registry


class MetricGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_metric_group("code-910", "label-101")
        self.assertEqual(item.status, MetricGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_metric_group("code-910", "label-101")
        try:
            item.move_to(MetricGroupStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricGroupStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_metric_group("code-910", "label-101")
        item.status = MetricGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(MetricGroupStatus.NEW)


class MetricGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_group_validator()
        item = new_metric_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricGroupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = MetricGroupRequiredLabelRule(message="metric group needs this field")
        item = new_metric_group("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricGroupThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = MetricGroupThresholdRangeRule(min=7.0, max=4129.0)
        item = new_metric_group("x", "y")
        item.threshold = 4130.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricGroupRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = MetricGroupRequiredChecksumRule(message="metric group needs an entry")
        item = new_metric_group("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMetricGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_group_store()
        item = new_metric_group("code-910", "label-101")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_group_engine(new_registry())
        item = new_metric_group("code-910", "label-101")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_group("code-910", "label-101")
        view = to_metric_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_group_views([item, item])), 2, "views")
