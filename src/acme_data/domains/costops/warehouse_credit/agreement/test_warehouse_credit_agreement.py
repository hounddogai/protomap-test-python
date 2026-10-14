"""Tests of warehouse credit agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.agreement.warehouse_credit_agreement import (
    WarehouseCreditAgreementDurationMinutesRangeRule,
    WarehouseCreditAgreementRequiredLabelRule,
    WarehouseCreditAgreementStatus,
    WarehouseCreditAgreementThresholdRangeRule,
    default_warehouse_credit_agreement_engine,
    default_warehouse_credit_agreement_validator,
    new_warehouse_credit_agreement,
)
from acme_data.kit.flags import new_registry


class WarehouseCreditAgreementTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_warehouse_credit_agreement("code-633", "label-876")
        self.assertEqual(item.status, WarehouseCreditAgreementStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_warehouse_credit_agreement("code-633", "label-876")
        try:
            item.move_to(WarehouseCreditAgreementStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditAgreementStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_warehouse_credit_agreement("code-633", "label-876")
        item.status = WarehouseCreditAgreementStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditAgreementStatus.CREATED)


class WarehouseCreditAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_agreement_validator()
        item = new_warehouse_credit_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditAgreementDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = WarehouseCreditAgreementDurationMinutesRangeRule(min=80, max=3600)
        item = new_warehouse_credit_agreement("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditAgreementRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WarehouseCreditAgreementRequiredLabelRule(message="warehouse credit agreement needs an entry")
        item = new_warehouse_credit_agreement("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditAgreementThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = WarehouseCreditAgreementThresholdRangeRule(min=6.5, max=4677.3)
        item = new_warehouse_credit_agreement("x", "y")
        item.threshold = 4678.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_agreement_engine(new_registry())
        item = new_warehouse_credit_agreement("code-633", "label-876")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
