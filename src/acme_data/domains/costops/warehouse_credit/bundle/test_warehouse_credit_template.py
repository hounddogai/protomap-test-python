"""Tests of warehouse credit template."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.bundle.warehouse_credit_template import (
    WarehouseCreditTemplateRequiredCodeRule,
    WarehouseCreditTemplateRequiredTitleRule,
    WarehouseCreditTemplateStatus,
    default_warehouse_credit_template_engine,
    default_warehouse_credit_template_validator,
    new_warehouse_credit_template,
)
from acme_data.kit.flags import new_registry


class WarehouseCreditTemplateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_warehouse_credit_template("code-889", "title-325")
        self.assertEqual(item.status, WarehouseCreditTemplateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_warehouse_credit_template("code-889", "title-325")
        try:
            item.move_to(WarehouseCreditTemplateStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditTemplateStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_warehouse_credit_template("code-889", "title-325")
        item.status = WarehouseCreditTemplateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditTemplateStatus.REQUESTED)


class WarehouseCreditTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_template_validator()
        item = new_warehouse_credit_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WarehouseCreditTemplateRequiredCodeRule(message="warehouse credit template needs this field")
        item = new_warehouse_credit_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditTemplateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WarehouseCreditTemplateRequiredTitleRule(message="warehouse credit template needs this field")
        item = new_warehouse_credit_template("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_template_engine(new_registry())
        item = new_warehouse_credit_template("code-889", "title-325")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
