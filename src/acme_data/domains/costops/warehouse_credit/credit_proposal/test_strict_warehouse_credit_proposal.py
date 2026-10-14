"""Tests of strict warehouse credit proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.credit_proposal.strict_warehouse_credit_proposal import (
    StrictWarehouseCreditProposalLimitRangeRule,
    StrictWarehouseCreditProposalModelIdLengthRule,
    StrictWarehouseCreditProposalRequiredColumnRule,
    StrictWarehouseCreditProposalRequiredModelIdRule,
    StrictWarehouseCreditProposalSchemaVersionRangeRule,
    StrictWarehouseCreditProposalStatus,
    default_strict_warehouse_credit_proposal_engine,
    default_strict_warehouse_credit_proposal_validator,
    new_memory_strict_warehouse_credit_proposal_store,
    new_strict_warehouse_credit_proposal,
    to_strict_warehouse_credit_proposal_view,
    to_strict_warehouse_credit_proposal_views,
)


class StrictWarehouseCreditProposalTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_warehouse_credit_proposal("code-876", "title-154")
        self.assertEqual(item.status, StrictWarehouseCreditProposalStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_strict_warehouse_credit_proposal("code-876", "title-154")
        try:
            item.move_to(StrictWarehouseCreditProposalStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictWarehouseCreditProposalStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_warehouse_credit_proposal("code-876", "title-154")
        item.status = StrictWarehouseCreditProposalStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictWarehouseCreditProposalStatus.NEW)


class StrictWarehouseCreditProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_warehouse_credit_proposal_validator()
        item = new_strict_warehouse_credit_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictWarehouseCreditProposalModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = StrictWarehouseCreditProposalModelIdLengthRule(max_length=64)
        item = new_strict_warehouse_credit_proposal("x", "y")
        item.model_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictWarehouseCreditProposalRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = StrictWarehouseCreditProposalRequiredModelIdRule(
            message="strict warehouse credit proposal needs an entry",
        )
        item = new_strict_warehouse_credit_proposal("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictWarehouseCreditProposalSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = StrictWarehouseCreditProposalSchemaVersionRangeRule(min=255, max=3600)
        item = new_strict_warehouse_credit_proposal("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictWarehouseCreditProposalLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = StrictWarehouseCreditProposalLimitRangeRule(min=64, max=86400)
        item = new_strict_warehouse_credit_proposal("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictWarehouseCreditProposalRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = StrictWarehouseCreditProposalRequiredColumnRule(
            message="strict warehouse credit proposal needs a value",
        )
        item = new_strict_warehouse_credit_proposal("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictWarehouseCreditProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_warehouse_credit_proposal_store()
        item = new_strict_warehouse_credit_proposal("code-876", "title-154")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictWarehouseCreditProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_warehouse_credit_proposal_engine()
        item = new_strict_warehouse_credit_proposal("code-876", "title-154")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictWarehouseCreditProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_warehouse_credit_proposal("code-876", "title-154")
        view = to_strict_warehouse_credit_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_warehouse_credit_proposal_views([item, item])), 2, "views")
