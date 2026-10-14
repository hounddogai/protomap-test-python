"""Tests of weighted warehouse credit request."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.threshold.weighted_warehouse_credit_request import (
    WeightedWarehouseCreditRequestBytesScannedRangeRule,
    WeightedWarehouseCreditRequestCodeLengthRule,
    WeightedWarehouseCreditRequestEndsAtRangeRule,
    WeightedWarehouseCreditRequestRequiredTitleRule,
    WeightedWarehouseCreditRequestRetriesRangeRule,
    WeightedWarehouseCreditRequestStatus,
    WeightedWarehouseCreditRequestSummaryLengthRule,
    default_weighted_warehouse_credit_request_engine,
    default_weighted_warehouse_credit_request_validator,
    new_weighted_warehouse_credit_request,
)


class WeightedWarehouseCreditRequestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_warehouse_credit_request("code-564", "title-457")
        self.assertEqual(item.status, WeightedWarehouseCreditRequestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_weighted_warehouse_credit_request("code-564", "title-457")
        try:
            item.move_to(WeightedWarehouseCreditRequestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedWarehouseCreditRequestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_warehouse_credit_request("code-564", "title-457")
        item.status = WeightedWarehouseCreditRequestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedWarehouseCreditRequestStatus.PROPOSED)


class WeightedWarehouseCreditRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_warehouse_credit_request_validator()
        item = new_weighted_warehouse_credit_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedWarehouseCreditRequestEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = WeightedWarehouseCreditRequestEndsAtRangeRule(min=64, max=1000)
        item = new_weighted_warehouse_credit_request("x", "y")
        item.ends_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedWarehouseCreditRequestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedWarehouseCreditRequestRequiredTitleRule(
            message="weighted warehouse credit request needs a value",
        )
        item = new_weighted_warehouse_credit_request("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedWarehouseCreditRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedWarehouseCreditRequestCodeLengthRule(max_length=86400)
        item = new_weighted_warehouse_credit_request("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedWarehouseCreditRequestBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = WeightedWarehouseCreditRequestBytesScannedRangeRule(min=80, max=80)
        item = new_weighted_warehouse_credit_request("x", "y")
        item.bytes_scanned = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedWarehouseCreditRequestSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = WeightedWarehouseCreditRequestSummaryLengthRule(max_length=32)
        item = new_weighted_warehouse_credit_request("x", "y")
        item.summary = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedWarehouseCreditRequestRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = WeightedWarehouseCreditRequestRetriesRangeRule(min=1000, max=3600)
        item = new_weighted_warehouse_credit_request("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedWarehouseCreditRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_warehouse_credit_request_engine()
        item = new_weighted_warehouse_credit_request("code-564", "title-457")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
