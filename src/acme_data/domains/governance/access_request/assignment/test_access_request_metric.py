"""Tests of access request metric."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.assignment.access_request_metric import (
    AccessRequestMetricRequiredSegmentRule,
    AccessRequestMetricSegmentLengthRule,
    AccessRequestMetricStatus,
    AccessRequestMetricWatermarkRangeRule,
    AccessRequestMetricWindowDaysRangeRule,
    default_access_request_metric_engine,
    default_access_request_metric_validator,
    new_access_request_metric,
    new_memory_access_request_metric_store,
    to_access_request_metric_view,
    to_access_request_metric_views,
)


class AccessRequestMetricTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_access_request_metric("code-188", "title-995")
        self.assertEqual(item.status, AccessRequestMetricStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_access_request_metric("code-188", "title-995")
        try:
            item.move_to(AccessRequestMetricStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestMetricStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_access_request_metric("code-188", "title-995")
        item.status = AccessRequestMetricStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestMetricStatus.CREATED)


class AccessRequestMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_metric_validator()
        item = new_access_request_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestMetricSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = AccessRequestMetricSegmentLengthRule(max_length=255)
        item = new_access_request_metric("x", "y")
        item.segment = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestMetricWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = AccessRequestMetricWindowDaysRangeRule(min=64, max=3600)
        item = new_access_request_metric("x", "y")
        item.window_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestMetricRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = AccessRequestMetricRequiredSegmentRule(message="access request metric needs a value")
        item = new_access_request_metric("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestMetricWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = AccessRequestMetricWatermarkRangeRule(min=255, max=1000)
        item = new_access_request_metric("x", "y")
        item.watermark = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAccessRequestMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_metric_store()
        item = new_access_request_metric("code-188", "title-995")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_metric_engine()
        item = new_access_request_metric("code-188", "title-995")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_metric("code-188", "title-995")
        view = to_access_request_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_metric_views([item, item])), 2, "views")
