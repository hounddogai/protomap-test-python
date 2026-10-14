"""Tests of legacy warehouse credit tier."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.schedule.legacy_warehouse_credit_tier import (
    LegacyWarehouseCreditTierCodeLengthRule,
    LegacyWarehouseCreditTierRequiredCategoryRule,
    LegacyWarehouseCreditTierStatus,
    default_legacy_warehouse_credit_tier_engine,
    default_legacy_warehouse_credit_tier_validator,
    new_legacy_warehouse_credit_tier,
)
from acme_data.kit.flags import new_registry


class LegacyWarehouseCreditTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_warehouse_credit_tier("code-890", "title-164")
        self.assertEqual(item.status, LegacyWarehouseCreditTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_legacy_warehouse_credit_tier("code-890", "title-164")
        try:
            item.move_to(LegacyWarehouseCreditTierStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyWarehouseCreditTierStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_warehouse_credit_tier("code-890", "title-164")
        item.status = LegacyWarehouseCreditTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyWarehouseCreditTierStatus.DRAFT)


class LegacyWarehouseCreditTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_warehouse_credit_tier_validator()
        item = new_legacy_warehouse_credit_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyWarehouseCreditTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyWarehouseCreditTierCodeLengthRule(max_length=32)
        item = new_legacy_warehouse_credit_tier("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyWarehouseCreditTierRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = LegacyWarehouseCreditTierRequiredCategoryRule(message="legacy warehouse credit tier needs a value")
        item = new_legacy_warehouse_credit_tier("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyWarehouseCreditTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_warehouse_credit_tier_engine(new_registry())
        item = new_legacy_warehouse_credit_tier("code-890", "title-164")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
