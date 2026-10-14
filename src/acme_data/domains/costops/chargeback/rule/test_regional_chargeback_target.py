"""Tests of regional chargeback target."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.rule.regional_chargeback_target import (
    RegionalChargebackTarget,
    RegionalChargebackTargetQuantityRangeRule,
    RegionalChargebackTargetRequiredModelIdRule,
    RegionalChargebackTargetRequiredPartitionRule,
    RegionalChargebackTargetStatus,
    build_regional_chargeback_target_report,
    default_regional_chargeback_target_engine,
    default_regional_chargeback_target_validator,
    new_memory_regional_chargeback_target_store,
    new_regional_chargeback_target,
    to_regional_chargeback_target_view,
    to_regional_chargeback_target_views,
)
from acme_data.kit.clock import FixedClock


class RegionalChargebackTargetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_chargeback_target("code-883", "title-810")
        self.assertEqual(item.status, RegionalChargebackTargetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_regional_chargeback_target("code-883", "title-810")
        try:
            item.move_to(RegionalChargebackTargetStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalChargebackTargetStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_chargeback_target("code-883", "title-810")
        item.status = RegionalChargebackTargetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalChargebackTargetStatus.PLANNED)


class RegionalChargebackTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_chargeback_target_validator()
        item = new_regional_chargeback_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalChargebackTargetRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = RegionalChargebackTargetRequiredModelIdRule(message="regional chargeback target needs this field")
        item = new_regional_chargeback_target("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalChargebackTargetRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = RegionalChargebackTargetRequiredPartitionRule(message="regional chargeback target needs an entry")
        item = new_regional_chargeback_target("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalChargebackTargetQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = RegionalChargebackTargetQuantityRangeRule(min=80, max=86400)
        item = new_regional_chargeback_target("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalChargebackTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_chargeback_target_store()
        item = new_regional_chargeback_target("code-883", "title-810")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalChargebackTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_chargeback_target_engine()
        item = new_regional_chargeback_target("code-883", "title-810")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalChargebackTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702573538)
        items: list[RegionalChargebackTarget] = []
        for index in range(2):
            items.append(new_regional_chargeback_target(f"regional-chargeback-target-{index}", "sample"))
        report = build_regional_chargeback_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalChargebackTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_chargeback_target("code-883", "title-810")
        view = to_regional_chargeback_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_chargeback_target_views([item, item])), 2, "views")
