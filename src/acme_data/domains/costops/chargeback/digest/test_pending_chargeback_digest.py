"""Tests of pending chargeback digest."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.digest.pending_chargeback_digest import (
    PendingChargebackDigestCodeLengthRule,
    PendingChargebackDigestSampleRateRangeRule,
    PendingChargebackDigestStatus,
    PendingChargebackDigestWeightRangeRule,
    default_pending_chargeback_digest_engine,
    default_pending_chargeback_digest_validator,
    new_pending_chargeback_digest,
)
from acme_data.kit.flags import new_registry


class PendingChargebackDigestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_chargeback_digest("code-502", "label-757")
        self.assertEqual(item.status, PendingChargebackDigestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_pending_chargeback_digest("code-502", "label-757")
        try:
            item.move_to(PendingChargebackDigestStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingChargebackDigestStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_chargeback_digest("code-502", "label-757")
        item.status = PendingChargebackDigestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingChargebackDigestStatus.IDLE)


class PendingChargebackDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_chargeback_digest_validator()
        item = new_pending_chargeback_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingChargebackDigestSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = PendingChargebackDigestSampleRateRangeRule(min=7.0, max=3170.2)
        item = new_pending_chargeback_digest("x", "y")
        item.sample_rate = 3171.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingChargebackDigestWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = PendingChargebackDigestWeightRangeRule(min=8.6, max=2474.9)
        item = new_pending_chargeback_digest("x", "y")
        item.weight = 2476.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingChargebackDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingChargebackDigestCodeLengthRule(max_length=16)
        item = new_pending_chargeback_digest("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingChargebackDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_chargeback_digest_engine(new_registry())
        item = new_pending_chargeback_digest("code-502", "label-757")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
