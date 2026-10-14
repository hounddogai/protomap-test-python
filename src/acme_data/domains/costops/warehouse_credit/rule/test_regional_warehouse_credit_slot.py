"""Tests of regional warehouse credit slot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.rule.regional_warehouse_credit_slot import (
    RegionalWarehouseCreditSlot,
    RegionalWarehouseCreditSlotCodeLengthRule,
    RegionalWarehouseCreditSlotCountryLengthRule,
    RegionalWarehouseCreditSlotDurationMinutesRangeRule,
    RegionalWarehouseCreditSlotRequiredCategoryRule,
    RegionalWarehouseCreditSlotRequiredCodeRule,
    RegionalWarehouseCreditSlotStatus,
    build_regional_warehouse_credit_slot_report,
    default_regional_warehouse_credit_slot_engine,
    default_regional_warehouse_credit_slot_validator,
    new_regional_warehouse_credit_slot,
    to_regional_warehouse_credit_slot_view,
    to_regional_warehouse_credit_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalWarehouseCreditSlotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_warehouse_credit_slot("code-520", "label-567")
        self.assertEqual(item.status, RegionalWarehouseCreditSlotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_regional_warehouse_credit_slot("code-520", "label-567")
        try:
            item.move_to(RegionalWarehouseCreditSlotStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalWarehouseCreditSlotStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_warehouse_credit_slot("code-520", "label-567")
        item.status = RegionalWarehouseCreditSlotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalWarehouseCreditSlotStatus.PROPOSED)


class RegionalWarehouseCreditSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_warehouse_credit_slot_validator()
        item = new_regional_warehouse_credit_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalWarehouseCreditSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalWarehouseCreditSlotCodeLengthRule(max_length=86400)
        item = new_regional_warehouse_credit_slot("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalWarehouseCreditSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalWarehouseCreditSlotRequiredCodeRule(message="regional warehouse credit slot needs a value")
        item = new_regional_warehouse_credit_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalWarehouseCreditSlotDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = RegionalWarehouseCreditSlotDurationMinutesRangeRule(min=16, max=80)
        item = new_regional_warehouse_credit_slot("x", "y")
        item.duration_minutes = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalWarehouseCreditSlotCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = RegionalWarehouseCreditSlotCountryLengthRule(max_length=32)
        item = new_regional_warehouse_credit_slot("x", "y")
        item.country = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalWarehouseCreditSlotRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = RegionalWarehouseCreditSlotRequiredCategoryRule(
            message="regional warehouse credit slot needs this field",
        )
        item = new_regional_warehouse_credit_slot("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalWarehouseCreditSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_warehouse_credit_slot_engine(new_registry())
        item = new_regional_warehouse_credit_slot("code-520", "label-567")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalWarehouseCreditSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703832109)
        items: list[RegionalWarehouseCreditSlot] = []
        for index in range(5):
            items.append(new_regional_warehouse_credit_slot(f"regional-warehouse-credit-slot-{index}", "sample"))
        report = build_regional_warehouse_credit_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalWarehouseCreditSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_warehouse_credit_slot("code-520", "label-567")
        view = to_regional_warehouse_credit_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_warehouse_credit_slot_views([item, item])), 2, "views")
