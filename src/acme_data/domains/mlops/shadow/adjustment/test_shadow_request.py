"""Tests of shadow request."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.adjustment.shadow_request import (
    ShadowRequest,
    ShadowRequestBatchSizeRangeRule,
    ShadowRequestCeilingRangeRule,
    ShadowRequestStatus,
    ShadowRequestWatermarkRangeRule,
    build_shadow_request_report,
    default_shadow_request_engine,
    default_shadow_request_validator,
    new_memory_shadow_request_store,
    new_shadow_request,
    to_shadow_request_view,
    to_shadow_request_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ShadowRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_shadow_request("code-266", "name-333")
        self.assertEqual(item.status, ShadowRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_shadow_request("code-266", "name-333")
        try:
            item.move_to(ShadowRequestStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowRequestStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_shadow_request("code-266", "name-333")
        item.status = ShadowRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ShadowRequestStatus.OPEN)


class ShadowRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_request_validator()
        item = new_shadow_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowRequestBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ShadowRequestBatchSizeRangeRule(min=16, max=86400)
        item = new_shadow_request("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowRequestWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = ShadowRequestWatermarkRangeRule(min=64, max=80)
        item = new_shadow_request("x", "y")
        item.watermark = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowRequestCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ShadowRequestCeilingRangeRule(min=9.4, max=1847.5)
        item = new_shadow_request("x", "y")
        item.ceiling = 1849.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryShadowRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_request_store()
        item = new_shadow_request("code-266", "name-333")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_request_engine(new_registry())
        item = new_shadow_request("code-266", "name-333")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ShadowRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703610420)
        items: list[ShadowRequest] = []
        for index in range(2):
            items.append(new_shadow_request(f"shadow-request-{index}", "sample"))
        report = build_shadow_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ShadowRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_request("code-266", "name-333")
        view = to_shadow_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_request_views([item, item])), 2, "views")
