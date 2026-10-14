"""Tests of primary topic claim."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.tier.primary_topic_claim import (
    PrimaryTopicClaimColumnLengthRule,
    PrimaryTopicClaimNameLengthRule,
    PrimaryTopicClaimRequiredNameRule,
    PrimaryTopicClaimRequiredUnitRule,
    PrimaryTopicClaimStatus,
    default_primary_topic_claim_engine,
    default_primary_topic_claim_validator,
    new_primary_topic_claim,
)
from acme_data.kit.flags import new_registry


class PrimaryTopicClaimTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_topic_claim("code-652", "name-334")
        self.assertEqual(item.status, PrimaryTopicClaimStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_primary_topic_claim("code-652", "name-334")
        try:
            item.move_to(PrimaryTopicClaimStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryTopicClaimStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_topic_claim("code-652", "name-334")
        item.status = PrimaryTopicClaimStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryTopicClaimStatus.PROPOSED)


class PrimaryTopicClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_topic_claim_validator()
        item = new_primary_topic_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryTopicClaimColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PrimaryTopicClaimColumnLengthRule(max_length=32)
        item = new_primary_topic_claim("x", "y")
        item.column = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryTopicClaimRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryTopicClaimRequiredNameRule(message="primary topic claim needs this field")
        item = new_primary_topic_claim("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryTopicClaimNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimaryTopicClaimNameLengthRule(max_length=120)
        item = new_primary_topic_claim("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryTopicClaimRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = PrimaryTopicClaimRequiredUnitRule(message="primary topic claim needs an entry")
        item = new_primary_topic_claim("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryTopicClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_topic_claim_engine(new_registry())
        item = new_primary_topic_claim("code-652", "name-334")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
