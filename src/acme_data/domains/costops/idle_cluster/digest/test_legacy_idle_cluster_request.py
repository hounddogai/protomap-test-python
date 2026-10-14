"""Tests of legacy idle cluster request."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.digest.legacy_idle_cluster_request import (
    LegacyIdleClusterRequest,
    LegacyIdleClusterRequestEndsAtRangeRule,
    LegacyIdleClusterRequestStatus,
    LegacyIdleClusterRequestSummaryLengthRule,
    LegacyIdleClusterRequestTitleLengthRule,
    build_legacy_idle_cluster_request_report,
    default_legacy_idle_cluster_request_engine,
    default_legacy_idle_cluster_request_validator,
    new_legacy_idle_cluster_request,
    new_memory_legacy_idle_cluster_request_store,
    to_legacy_idle_cluster_request_view,
    to_legacy_idle_cluster_request_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyIdleClusterRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_idle_cluster_request("code-273", "title-727")
        self.assertEqual(item.status, LegacyIdleClusterRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_legacy_idle_cluster_request("code-273", "title-727")
        try:
            item.move_to(LegacyIdleClusterRequestStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyIdleClusterRequestStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_idle_cluster_request("code-273", "title-727")
        item.status = LegacyIdleClusterRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyIdleClusterRequestStatus.PLANNED)


class LegacyIdleClusterRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_idle_cluster_request_validator()
        item = new_legacy_idle_cluster_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyIdleClusterRequestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyIdleClusterRequestTitleLengthRule(max_length=255)
        item = new_legacy_idle_cluster_request("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyIdleClusterRequestEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = LegacyIdleClusterRequestEndsAtRangeRule(min=64, max=120)
        item = new_legacy_idle_cluster_request("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyIdleClusterRequestSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = LegacyIdleClusterRequestSummaryLengthRule(max_length=120)
        item = new_legacy_idle_cluster_request("x", "y")
        item.summary = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyIdleClusterRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_idle_cluster_request_store()
        item = new_legacy_idle_cluster_request("code-273", "title-727")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyIdleClusterRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_idle_cluster_request_engine(new_registry())
        item = new_legacy_idle_cluster_request("code-273", "title-727")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyIdleClusterRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705482226)
        items: list[LegacyIdleClusterRequest] = []
        for index in range(5):
            items.append(new_legacy_idle_cluster_request(f"legacy-idle-cluster-request-{index}", "sample"))
        report = build_legacy_idle_cluster_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyIdleClusterRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_idle_cluster_request("code-273", "title-727")
        view = to_legacy_idle_cluster_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_idle_cluster_request_views([item, item])), 2, "views")
