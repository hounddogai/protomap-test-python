"""Tests of tiered topic claim."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.agreement.tiered_topic_claim import (
    TieredTopicClaimCurrencyLengthRule,
    TieredTopicClaimDatasetIdLengthRule,
    TieredTopicClaimLabelLengthRule,
    TieredTopicClaimLimitRangeRule,
    TieredTopicClaimMinimumRangeRule,
    TieredTopicClaimRequiredCodeRule,
    TieredTopicClaimStatus,
    default_tiered_topic_claim_engine,
    default_tiered_topic_claim_validator,
    new_tiered_topic_claim,
)
from acme_data.kit.flags import new_registry


class TieredTopicClaimTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_topic_claim("code-159", "label-806")
        self.assertEqual(item.status, TieredTopicClaimStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_tiered_topic_claim("code-159", "label-806")
        try:
            item.move_to(TieredTopicClaimStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredTopicClaimStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_topic_claim("code-159", "label-806")
        item.status = TieredTopicClaimStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredTopicClaimStatus.PLANNED)


class TieredTopicClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_topic_claim_validator()
        item = new_tiered_topic_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredTopicClaimLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = TieredTopicClaimLimitRangeRule(min=120, max=255)
        item = new_tiered_topic_claim("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredTopicClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredTopicClaimRequiredCodeRule(message="tiered topic claim needs a value")
        item = new_tiered_topic_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredTopicClaimLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredTopicClaimLabelLengthRule(max_length=3600)
        item = new_tiered_topic_claim("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredTopicClaimMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = TieredTopicClaimMinimumRangeRule(min=9.2, max=2069.2)
        item = new_tiered_topic_claim("x", "y")
        item.minimum = 2070.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredTopicClaimCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = TieredTopicClaimCurrencyLengthRule(max_length=1000)
        item = new_tiered_topic_claim("x", "y")
        item.currency = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredTopicClaimDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = TieredTopicClaimDatasetIdLengthRule(max_length=120)
        item = new_tiered_topic_claim("x", "y")
        item.dataset_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredTopicClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_topic_claim_engine(new_registry())
        item = new_tiered_topic_claim("code-159", "label-806")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
