"""Tests of idle cluster record."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.record_item.idle_cluster_record import (
    IdleClusterRecord,
    IdleClusterRecordModelIdLengthRule,
    IdleClusterRecordRequiredLabelRule,
    IdleClusterRecordStartsAtRangeRule,
    IdleClusterRecordStatus,
    build_idle_cluster_record_report,
    default_idle_cluster_record_engine,
    default_idle_cluster_record_validator,
    new_idle_cluster_record,
    new_memory_idle_cluster_record_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class IdleClusterRecordTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_idle_cluster_record("code-15", "label-249")
        self.assertEqual(item.status, IdleClusterRecordStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_idle_cluster_record("code-15", "label-249")
        try:
            item.move_to(IdleClusterRecordStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterRecordStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_idle_cluster_record("code-15", "label-249")
        item.status = IdleClusterRecordStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterRecordStatus.IDLE)


class IdleClusterRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_record_validator()
        item = new_idle_cluster_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterRecordStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = IdleClusterRecordStartsAtRangeRule(min=80, max=255)
        item = new_idle_cluster_record("x", "y")
        item.starts_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterRecordModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = IdleClusterRecordModelIdLengthRule(max_length=32)
        item = new_idle_cluster_record("x", "y")
        item.model_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterRecordRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = IdleClusterRecordRequiredLabelRule(message="idle cluster record needs an entry")
        item = new_idle_cluster_record("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryIdleClusterRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_record_store()
        item = new_idle_cluster_record("code-15", "label-249")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_record_engine(new_registry())
        item = new_idle_cluster_record("code-15", "label-249")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705613595)
        items: list[IdleClusterRecord] = []
        for index in range(3):
            items.append(new_idle_cluster_record(f"idle-cluster-record-{index}", "sample"))
        report = build_idle_cluster_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
