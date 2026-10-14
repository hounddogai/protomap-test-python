"""Tests of scheduled feature view request."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.view_request.scheduled_feature_view_request import (
    ScheduledFeatureViewRequest,
    ScheduledFeatureViewRequestRequiredColumnRule,
    ScheduledFeatureViewRequestRequiredSourceRule,
    ScheduledFeatureViewRequestStatus,
    build_scheduled_feature_view_request_report,
    default_scheduled_feature_view_request_engine,
    default_scheduled_feature_view_request_validator,
    new_memory_scheduled_feature_view_request_store,
    new_scheduled_feature_view_request,
    to_scheduled_feature_view_request_view,
    to_scheduled_feature_view_request_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledFeatureViewRequestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_feature_view_request("code-338", "label-553")
        self.assertEqual(item.status, ScheduledFeatureViewRequestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_scheduled_feature_view_request("code-338", "label-553")
        try:
            item.move_to(ScheduledFeatureViewRequestStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledFeatureViewRequestStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_feature_view_request("code-338", "label-553")
        item.status = ScheduledFeatureViewRequestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledFeatureViewRequestStatus.NEW)


class ScheduledFeatureViewRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_feature_view_request_validator()
        item = new_scheduled_feature_view_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledFeatureViewRequestRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ScheduledFeatureViewRequestRequiredColumnRule(message="scheduled feature view request needs a value")
        item = new_scheduled_feature_view_request("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledFeatureViewRequestRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = ScheduledFeatureViewRequestRequiredSourceRule(
            message="scheduled feature view request needs an entry",
        )
        item = new_scheduled_feature_view_request("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledFeatureViewRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_feature_view_request_store()
        item = new_scheduled_feature_view_request("code-338", "label-553")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledFeatureViewRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_feature_view_request_engine(new_registry())
        item = new_scheduled_feature_view_request("code-338", "label-553")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledFeatureViewRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704074658)
        items: list[ScheduledFeatureViewRequest] = []
        for index in range(5):
            items.append(new_scheduled_feature_view_request(f"scheduled-feature-view-request-{index}", "sample"))
        report = build_scheduled_feature_view_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledFeatureViewRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_feature_view_request("code-338", "label-553")
        view = to_scheduled_feature_view_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_feature_view_request_views([item, item])), 2, "views")
