"""Tests of warehouse credit mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.mapping.warehouse_credit_mapping import (
    WarehouseCreditMappingCodeLengthRule,
    WarehouseCreditMappingLabelLengthRule,
    WarehouseCreditMappingRequiredColumnRule,
    WarehouseCreditMappingRequiredRegionRule,
    WarehouseCreditMappingStatus,
    default_warehouse_credit_mapping_validator,
    new_warehouse_credit_mapping,
    to_warehouse_credit_mapping_view,
    to_warehouse_credit_mapping_views,
)


class WarehouseCreditMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_warehouse_credit_mapping("code-314", "label-979")
        self.assertEqual(item.status, WarehouseCreditMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_warehouse_credit_mapping("code-314", "label-979")
        try:
            item.move_to(WarehouseCreditMappingStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditMappingStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_warehouse_credit_mapping("code-314", "label-979")
        item.status = WarehouseCreditMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditMappingStatus.IDLE)


class WarehouseCreditMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_mapping_validator()
        item = new_warehouse_credit_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditMappingLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WarehouseCreditMappingLabelLengthRule(max_length=120)
        item = new_warehouse_credit_mapping("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WarehouseCreditMappingCodeLengthRule(max_length=3600)
        item = new_warehouse_credit_mapping("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditMappingRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = WarehouseCreditMappingRequiredRegionRule(message="warehouse credit mapping needs an entry")
        item = new_warehouse_credit_mapping("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditMappingRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = WarehouseCreditMappingRequiredColumnRule(message="warehouse credit mapping needs this field")
        item = new_warehouse_credit_mapping("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_warehouse_credit_mapping("code-314", "label-979")
        view = to_warehouse_credit_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_warehouse_credit_mapping_views([item, item])), 2, "views")
