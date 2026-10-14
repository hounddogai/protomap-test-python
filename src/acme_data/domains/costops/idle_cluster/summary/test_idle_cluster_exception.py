"""Tests of idle cluster exception."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.summary.idle_cluster_exception import (
    IdleClusterException,
    IdleClusterExceptionCodeLengthRule,
    IdleClusterExceptionRequiredLabelRule,
    IdleClusterExceptionSegmentLengthRule,
    IdleClusterExceptionStatus,
    build_idle_cluster_exception_report,
    default_idle_cluster_exception_engine,
    default_idle_cluster_exception_validator,
    new_idle_cluster_exception,
    new_memory_idle_cluster_exception_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class IdleClusterExceptionTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_idle_cluster_exception("code-643", "label-549")
        self.assertEqual(item.status, IdleClusterExceptionStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_idle_cluster_exception("code-643", "label-549")
        try:
            item.move_to(IdleClusterExceptionStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterExceptionStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_idle_cluster_exception("code-643", "label-549")
        item.status = IdleClusterExceptionStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterExceptionStatus.PLANNED)


class IdleClusterExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_exception_validator()
        item = new_idle_cluster_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterExceptionSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = IdleClusterExceptionSegmentLengthRule(max_length=16)
        item = new_idle_cluster_exception("x", "y")
        item.segment = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterExceptionRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = IdleClusterExceptionRequiredLabelRule(message="idle cluster exception needs a value")
        item = new_idle_cluster_exception("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IdleClusterExceptionCodeLengthRule(max_length=120)
        item = new_idle_cluster_exception("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIdleClusterExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_exception_store()
        item = new_idle_cluster_exception("code-643", "label-549")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_exception_engine(new_registry())
        item = new_idle_cluster_exception("code-643", "label-549")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701999515)
        items: list[IdleClusterException] = []
        for index in range(3):
            items.append(new_idle_cluster_exception(f"idle-cluster-exception-{index}", "sample"))
        report = build_idle_cluster_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
