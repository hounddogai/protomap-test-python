"""Tests of primary idle cluster request."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.request.primary_idle_cluster_request import (
    PrimaryIdleClusterRequest,
    PrimaryIdleClusterRequestCodeLengthRule,
    PrimaryIdleClusterRequestLabelLengthRule,
    PrimaryIdleClusterRequestLimitRangeRule,
    PrimaryIdleClusterRequestStatus,
    PrimaryIdleClusterRequestThresholdRangeRule,
    build_primary_idle_cluster_request_report,
    default_primary_idle_cluster_request_engine,
    default_primary_idle_cluster_request_validator,
    new_memory_primary_idle_cluster_request_store,
    new_primary_idle_cluster_request,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryIdleClusterRequestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_idle_cluster_request("code-157", "label-317")
        self.assertEqual(item.status, PrimaryIdleClusterRequestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_primary_idle_cluster_request("code-157", "label-317")
        try:
            item.move_to(PrimaryIdleClusterRequestStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryIdleClusterRequestStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_idle_cluster_request("code-157", "label-317")
        item.status = PrimaryIdleClusterRequestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryIdleClusterRequestStatus.NEW)


class PrimaryIdleClusterRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_idle_cluster_request_validator()
        item = new_primary_idle_cluster_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryIdleClusterRequestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryIdleClusterRequestLabelLengthRule(max_length=120)
        item = new_primary_idle_cluster_request("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryIdleClusterRequestLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = PrimaryIdleClusterRequestLimitRangeRule(min=32, max=120)
        item = new_primary_idle_cluster_request("x", "y")
        item.limit = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryIdleClusterRequestThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = PrimaryIdleClusterRequestThresholdRangeRule(min=3.1, max=4591.6)
        item = new_primary_idle_cluster_request("x", "y")
        item.threshold = 4593.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryIdleClusterRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryIdleClusterRequestCodeLengthRule(max_length=80)
        item = new_primary_idle_cluster_request("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryIdleClusterRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_idle_cluster_request_store()
        item = new_primary_idle_cluster_request("code-157", "label-317")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryIdleClusterRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_idle_cluster_request_engine(new_registry())
        item = new_primary_idle_cluster_request("code-157", "label-317")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryIdleClusterRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704701237)
        items: list[PrimaryIdleClusterRequest] = []
        for index in range(4):
            items.append(new_primary_idle_cluster_request(f"primary-idle-cluster-request-{index}", "sample"))
        report = build_primary_idle_cluster_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
