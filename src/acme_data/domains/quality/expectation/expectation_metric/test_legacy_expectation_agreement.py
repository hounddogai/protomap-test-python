"""Tests of legacy expectation agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_metric.legacy_expectation_agreement import (
    LegacyExpectationAgreementStatus,
    default_legacy_expectation_agreement_engine,
    new_legacy_expectation_agreement,
)
from acme_data.kit.flags import new_registry


class LegacyExpectationAgreementTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_expectation_agreement("code-534", "title-4")
        self.assertEqual(item.status, LegacyExpectationAgreementStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_legacy_expectation_agreement("code-534", "title-4")
        try:
            item.move_to(LegacyExpectationAgreementStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyExpectationAgreementStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_expectation_agreement("code-534", "title-4")
        item.status = LegacyExpectationAgreementStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyExpectationAgreementStatus.DRAFT)


class LegacyExpectationAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_expectation_agreement_engine(new_registry())
        item = new_legacy_expectation_agreement("code-534", "title-4")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
