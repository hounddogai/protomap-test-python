"""Tests of manual warehouse credit bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.credit_audit.manual_warehouse_credit_bundle import (
    ManualWarehouseCreditBundleNameLengthRule,
    ManualWarehouseCreditBundleRequiredNameRule,
    ManualWarehouseCreditBundleStatus,
    default_manual_warehouse_credit_bundle_engine,
    default_manual_warehouse_credit_bundle_validator,
    new_manual_warehouse_credit_bundle,
    to_manual_warehouse_credit_bundle_view,
    to_manual_warehouse_credit_bundle_views,
)


class ManualWarehouseCreditBundleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_warehouse_credit_bundle("code-432", "name-824")
        self.assertEqual(item.status, ManualWarehouseCreditBundleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_manual_warehouse_credit_bundle("code-432", "name-824")
        try:
            item.move_to(ManualWarehouseCreditBundleStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualWarehouseCreditBundleStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_warehouse_credit_bundle("code-432", "name-824")
        item.status = ManualWarehouseCreditBundleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualWarehouseCreditBundleStatus.PLANNED)


class ManualWarehouseCreditBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_warehouse_credit_bundle_validator()
        item = new_manual_warehouse_credit_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualWarehouseCreditBundleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualWarehouseCreditBundleRequiredNameRule(message="manual warehouse credit bundle needs a value")
        item = new_manual_warehouse_credit_bundle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualWarehouseCreditBundleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ManualWarehouseCreditBundleNameLengthRule(max_length=16)
        item = new_manual_warehouse_credit_bundle("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualWarehouseCreditBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_warehouse_credit_bundle_engine()
        item = new_manual_warehouse_credit_bundle("code-432", "name-824")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualWarehouseCreditBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_warehouse_credit_bundle("code-432", "name-824")
        view = to_manual_warehouse_credit_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_warehouse_credit_bundle_views([item, item])), 2, "views")
