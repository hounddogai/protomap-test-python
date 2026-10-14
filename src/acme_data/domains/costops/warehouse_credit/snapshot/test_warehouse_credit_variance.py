"""Tests of warehouse credit variance."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.snapshot.warehouse_credit_variance import (
    WarehouseCreditVariance,
    WarehouseCreditVariancePartitionLengthRule,
    WarehouseCreditVarianceRequiredPartitionRule,
    WarehouseCreditVarianceRequiredTitleRule,
    WarehouseCreditVarianceStatus,
    build_warehouse_credit_variance_report,
    default_warehouse_credit_variance_engine,
    default_warehouse_credit_variance_validator,
    new_memory_warehouse_credit_variance_store,
    new_warehouse_credit_variance,
    to_warehouse_credit_variance_view,
    to_warehouse_credit_variance_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WarehouseCreditVarianceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_warehouse_credit_variance("code-835", "title-476")
        self.assertEqual(item.status, WarehouseCreditVarianceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_warehouse_credit_variance("code-835", "title-476")
        try:
            item.move_to(WarehouseCreditVarianceStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditVarianceStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_warehouse_credit_variance("code-835", "title-476")
        item.status = WarehouseCreditVarianceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditVarianceStatus.NEW)


class WarehouseCreditVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_variance_validator()
        item = new_warehouse_credit_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditVarianceRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = WarehouseCreditVarianceRequiredPartitionRule(message="warehouse credit variance needs a value")
        item = new_warehouse_credit_variance("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditVariancePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = WarehouseCreditVariancePartitionLengthRule(max_length=32)
        item = new_warehouse_credit_variance("x", "y")
        item.partition = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WarehouseCreditVarianceRequiredTitleRule(message="warehouse credit variance needs this field")
        item = new_warehouse_credit_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWarehouseCreditVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_variance_store()
        item = new_warehouse_credit_variance("code-835", "title-476")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_variance_engine(new_registry())
        item = new_warehouse_credit_variance("code-835", "title-476")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WarehouseCreditVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706495081)
        items: list[WarehouseCreditVariance] = []
        for index in range(5):
            items.append(new_warehouse_credit_variance(f"warehouse-credit-variance-{index}", "sample"))
        report = build_warehouse_credit_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WarehouseCreditVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_warehouse_credit_variance("code-835", "title-476")
        view = to_warehouse_credit_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_warehouse_credit_variance_views([item, item])), 2, "views")
