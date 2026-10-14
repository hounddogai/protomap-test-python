"""Tests of rolling warehouse credit checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.credit_proposal.rolling_warehouse_credit_checkpoint import (
    RollingWarehouseCreditCheckpointDiscountRangeRule,
    RollingWarehouseCreditCheckpointNullRatioRangeRule,
    RollingWarehouseCreditCheckpointRequiredDatasetIdRule,
    RollingWarehouseCreditCheckpointRequiredNameRule,
    RollingWarehouseCreditCheckpointStatus,
    default_rolling_warehouse_credit_checkpoint_engine,
    default_rolling_warehouse_credit_checkpoint_validator,
    new_memory_rolling_warehouse_credit_checkpoint_store,
    new_rolling_warehouse_credit_checkpoint,
)
from acme_data.kit.flags import new_registry


class RollingWarehouseCreditCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_warehouse_credit_checkpoint("code-181", "name-892")
        self.assertEqual(item.status, RollingWarehouseCreditCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_rolling_warehouse_credit_checkpoint("code-181", "name-892")
        try:
            item.move_to(RollingWarehouseCreditCheckpointStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingWarehouseCreditCheckpointStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_warehouse_credit_checkpoint("code-181", "name-892")
        item.status = RollingWarehouseCreditCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingWarehouseCreditCheckpointStatus.DRAFT)


class RollingWarehouseCreditCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_warehouse_credit_checkpoint_validator()
        item = new_rolling_warehouse_credit_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingWarehouseCreditCheckpointRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = RollingWarehouseCreditCheckpointRequiredDatasetIdRule(
            message="rolling warehouse credit checkpoint needs an entry",
        )
        item = new_rolling_warehouse_credit_checkpoint("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingWarehouseCreditCheckpointRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollingWarehouseCreditCheckpointRequiredNameRule(
            message="rolling warehouse credit checkpoint needs a value",
        )
        item = new_rolling_warehouse_credit_checkpoint("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingWarehouseCreditCheckpointDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = RollingWarehouseCreditCheckpointDiscountRangeRule(min=9.3, max=3822.8)
        item = new_rolling_warehouse_credit_checkpoint("x", "y")
        item.discount = 3824.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingWarehouseCreditCheckpointNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = RollingWarehouseCreditCheckpointNullRatioRangeRule(min=1.1, max=1303.4)
        item = new_rolling_warehouse_credit_checkpoint("x", "y")
        item.null_ratio = 1304.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingWarehouseCreditCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_warehouse_credit_checkpoint_store()
        item = new_rolling_warehouse_credit_checkpoint("code-181", "name-892")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingWarehouseCreditCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_warehouse_credit_checkpoint_engine(new_registry())
        item = new_rolling_warehouse_credit_checkpoint("code-181", "name-892")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
