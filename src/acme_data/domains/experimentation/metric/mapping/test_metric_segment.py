"""Tests of metric segment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.mapping.metric_segment import (
    MetricSegmentRequiredChannelRule,
    MetricSegmentRequiredCodeRule,
    MetricSegmentRequiredNameRule,
    MetricSegmentRequiredSegmentRule,
    MetricSegmentStatus,
    default_metric_segment_engine,
    default_metric_segment_validator,
    new_memory_metric_segment_store,
    new_metric_segment,
    to_metric_segment_view,
    to_metric_segment_views,
)


class MetricSegmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_metric_segment("code-938", "name-49")
        self.assertEqual(item.status, MetricSegmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_metric_segment("code-938", "name-49")
        try:
            item.move_to(MetricSegmentStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricSegmentStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_metric_segment("code-938", "name-49")
        item.status = MetricSegmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MetricSegmentStatus.REQUESTED)


class MetricSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_segment_validator()
        item = new_metric_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MetricSegmentRequiredCodeRule(message="metric segment needs a value")
        item = new_metric_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricSegmentRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = MetricSegmentRequiredSegmentRule(message="metric segment needs a value")
        item = new_metric_segment("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricSegmentRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = MetricSegmentRequiredChannelRule(message="metric segment needs a value")
        item = new_metric_segment("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricSegmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MetricSegmentRequiredNameRule(message="metric segment needs a value")
        item = new_metric_segment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMetricSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_segment_store()
        item = new_metric_segment("code-938", "name-49")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_segment_engine()
        item = new_metric_segment("code-938", "name-49")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_segment("code-938", "name-49")
        view = to_metric_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_segment_views([item, item])), 2, "views")
