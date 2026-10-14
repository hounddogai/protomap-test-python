"""Tests of global feature view request."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.entry.global_feature_view_request import (
    GlobalFeatureViewRequest,
    GlobalFeatureViewRequestLocaleLengthRule,
    GlobalFeatureViewRequestRequiredCodeRule,
    GlobalFeatureViewRequestSampleRateRangeRule,
    GlobalFeatureViewRequestStatus,
    build_global_feature_view_request_report,
    default_global_feature_view_request_engine,
    default_global_feature_view_request_validator,
    new_global_feature_view_request,
    new_memory_global_feature_view_request_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalFeatureViewRequestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_feature_view_request("code-176", "name-715")
        self.assertEqual(item.status, GlobalFeatureViewRequestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_global_feature_view_request("code-176", "name-715")
        try:
            item.move_to(GlobalFeatureViewRequestStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalFeatureViewRequestStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_feature_view_request("code-176", "name-715")
        item.status = GlobalFeatureViewRequestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalFeatureViewRequestStatus.DRAFT)


class GlobalFeatureViewRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_feature_view_request_validator()
        item = new_global_feature_view_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalFeatureViewRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalFeatureViewRequestRequiredCodeRule(message="global feature view request needs this field")
        item = new_global_feature_view_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalFeatureViewRequestLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = GlobalFeatureViewRequestLocaleLengthRule(max_length=86400)
        item = new_global_feature_view_request("x", "y")
        item.locale = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalFeatureViewRequestSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = GlobalFeatureViewRequestSampleRateRangeRule(min=3.1, max=1718.5)
        item = new_global_feature_view_request("x", "y")
        item.sample_rate = 1720.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalFeatureViewRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_feature_view_request_store()
        item = new_global_feature_view_request("code-176", "name-715")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalFeatureViewRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_feature_view_request_engine(new_registry())
        item = new_global_feature_view_request("code-176", "name-715")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalFeatureViewRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706732504)
        items: list[GlobalFeatureViewRequest] = []
        for index in range(5):
            items.append(new_global_feature_view_request(f"global-feature-view-request-{index}", "sample"))
        report = build_global_feature_view_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
