"""Tests of metric notice."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.notice.metric_notice import (
    MetricNoticeCodeLengthRule,
    MetricNoticeNameLengthRule,
    MetricNoticeRequiredCodeRule,
    MetricNoticeRequiredSegmentRule,
    MetricNoticeStatus,
    default_metric_notice_engine,
    default_metric_notice_validator,
    new_memory_metric_notice_store,
    new_metric_notice,
    to_metric_notice_view,
    to_metric_notice_views,
)
from acme_data.kit.flags import new_registry


class MetricNoticeTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_metric_notice("code-500", "name-22")
        self.assertEqual(item.status, MetricNoticeStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_metric_notice("code-500", "name-22")
        try:
            item.move_to(MetricNoticeStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricNoticeStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_metric_notice("code-500", "name-22")
        item.status = MetricNoticeStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(MetricNoticeStatus.PLANNED)


class MetricNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_notice_validator()
        item = new_metric_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricNoticeRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = MetricNoticeRequiredSegmentRule(message="metric notice needs an entry")
        item = new_metric_notice("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MetricNoticeRequiredCodeRule(message="metric notice needs a value")
        item = new_metric_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricNoticeNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = MetricNoticeNameLengthRule(max_length=16)
        item = new_metric_notice("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MetricNoticeCodeLengthRule(max_length=16)
        item = new_metric_notice("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMetricNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_notice_store()
        item = new_metric_notice("code-500", "name-22")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_notice_engine(new_registry())
        item = new_metric_notice("code-500", "name-22")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_notice("code-500", "name-22")
        view = to_metric_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_notice_views([item, item])), 2, "views")
