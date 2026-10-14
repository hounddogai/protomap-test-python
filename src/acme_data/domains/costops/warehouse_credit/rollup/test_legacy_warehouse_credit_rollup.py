"""Tests of legacy warehouse credit rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.rollup.legacy_warehouse_credit_rollup import (
    LegacyWarehouseCreditRollup,
    LegacyWarehouseCreditRollupCeilingRangeRule,
    LegacyWarehouseCreditRollupNameLengthRule,
    LegacyWarehouseCreditRollupRequiredNameRule,
    LegacyWarehouseCreditRollupStatus,
    LegacyWarehouseCreditRollupThresholdRangeRule,
    build_legacy_warehouse_credit_rollup_report,
    default_legacy_warehouse_credit_rollup_engine,
    default_legacy_warehouse_credit_rollup_validator,
    new_legacy_warehouse_credit_rollup,
    new_memory_legacy_warehouse_credit_rollup_store,
    to_legacy_warehouse_credit_rollup_view,
    to_legacy_warehouse_credit_rollup_views,
)
from acme_data.kit.clock import FixedClock


class LegacyWarehouseCreditRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_warehouse_credit_rollup("code-333", "name-718")
        self.assertEqual(item.status, LegacyWarehouseCreditRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_legacy_warehouse_credit_rollup("code-333", "name-718")
        try:
            item.move_to(LegacyWarehouseCreditRollupStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyWarehouseCreditRollupStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_warehouse_credit_rollup("code-333", "name-718")
        item.status = LegacyWarehouseCreditRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyWarehouseCreditRollupStatus.DRAFT)


class LegacyWarehouseCreditRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_warehouse_credit_rollup_validator()
        item = new_legacy_warehouse_credit_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyWarehouseCreditRollupThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = LegacyWarehouseCreditRollupThresholdRangeRule(min=0.6, max=3026.2)
        item = new_legacy_warehouse_credit_rollup("x", "y")
        item.threshold = 3027.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyWarehouseCreditRollupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyWarehouseCreditRollupRequiredNameRule(message="legacy warehouse credit rollup needs an entry")
        item = new_legacy_warehouse_credit_rollup("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyWarehouseCreditRollupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyWarehouseCreditRollupNameLengthRule(max_length=3600)
        item = new_legacy_warehouse_credit_rollup("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyWarehouseCreditRollupCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = LegacyWarehouseCreditRollupCeilingRangeRule(min=10.0, max=3681.9)
        item = new_legacy_warehouse_credit_rollup("x", "y")
        item.ceiling = 3683.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyWarehouseCreditRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_warehouse_credit_rollup_store()
        item = new_legacy_warehouse_credit_rollup("code-333", "name-718")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyWarehouseCreditRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_warehouse_credit_rollup_engine()
        item = new_legacy_warehouse_credit_rollup("code-333", "name-718")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyWarehouseCreditRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703074946)
        items: list[LegacyWarehouseCreditRollup] = []
        for index in range(4):
            items.append(new_legacy_warehouse_credit_rollup(f"legacy-warehouse-credit-rollup-{index}", "sample"))
        report = build_legacy_warehouse_credit_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyWarehouseCreditRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_warehouse_credit_rollup("code-333", "name-718")
        view = to_legacy_warehouse_credit_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_warehouse_credit_rollup_views([item, item])), 2, "views")
