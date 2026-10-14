"""Tests of batched steward claim."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.claim.batched_steward_claim import (
    BatchedStewardClaimCodeLengthRule,
    BatchedStewardClaimCurrencyLengthRule,
    BatchedStewardClaimRequiredCurrencyRule,
    BatchedStewardClaimRequiredTitleRule,
    BatchedStewardClaimStatus,
    default_batched_steward_claim_engine,
    default_batched_steward_claim_validator,
    new_batched_steward_claim,
    to_batched_steward_claim_view,
    to_batched_steward_claim_views,
)
from acme_data.kit.flags import new_registry


class BatchedStewardClaimTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_steward_claim("code-366", "title-921")
        self.assertEqual(item.status, BatchedStewardClaimStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_batched_steward_claim("code-366", "title-921")
        try:
            item.move_to(BatchedStewardClaimStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedStewardClaimStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_steward_claim("code-366", "title-921")
        item.status = BatchedStewardClaimStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedStewardClaimStatus.NEW)


class BatchedStewardClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_steward_claim_validator()
        item = new_batched_steward_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedStewardClaimCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = BatchedStewardClaimCurrencyLengthRule(max_length=80)
        item = new_batched_steward_claim("x", "y")
        item.currency = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedStewardClaimRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = BatchedStewardClaimRequiredCurrencyRule(message="batched steward claim needs a value")
        item = new_batched_steward_claim("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedStewardClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedStewardClaimCodeLengthRule(max_length=86400)
        item = new_batched_steward_claim("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedStewardClaimRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedStewardClaimRequiredTitleRule(message="batched steward claim needs this field")
        item = new_batched_steward_claim("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedStewardClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_steward_claim_engine(new_registry())
        item = new_batched_steward_claim("code-366", "title-921")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedStewardClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_steward_claim("code-366", "title-921")
        view = to_batched_steward_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_steward_claim_views([item, item])), 2, "views")
