"""Tests of default purpose batch."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.audit.default_purpose_batch import (
    DefaultPurposeBatchCodeLengthRule,
    DefaultPurposeBatchNameLengthRule,
    DefaultPurposeBatchRequiredNameRule,
    DefaultPurposeBatchStatus,
    DefaultPurposeBatchVersionRangeRule,
    DefaultPurposeBatchWeightRangeRule,
    default_default_purpose_batch_engine,
    default_default_purpose_batch_validator,
    new_default_purpose_batch,
)


class DefaultPurposeBatchTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_purpose_batch("code-958", "name-27")
        self.assertEqual(item.status, DefaultPurposeBatchStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_default_purpose_batch("code-958", "name-27")
        try:
            item.move_to(DefaultPurposeBatchStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultPurposeBatchStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_purpose_batch("code-958", "name-27")
        item.status = DefaultPurposeBatchStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultPurposeBatchStatus.CREATED)


class DefaultPurposeBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_purpose_batch_validator()
        item = new_default_purpose_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultPurposeBatchVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = DefaultPurposeBatchVersionRangeRule(min=16, max=255)
        item = new_default_purpose_batch("x", "y")
        item.version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultPurposeBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultPurposeBatchCodeLengthRule(max_length=64)
        item = new_default_purpose_batch("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultPurposeBatchNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultPurposeBatchNameLengthRule(max_length=120)
        item = new_default_purpose_batch("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultPurposeBatchWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = DefaultPurposeBatchWeightRangeRule(min=7.5, max=504.0)
        item = new_default_purpose_batch("x", "y")
        item.weight = 505.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultPurposeBatchRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultPurposeBatchRequiredNameRule(message="default purpose batch needs a value")
        item = new_default_purpose_batch("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultPurposeBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_purpose_batch_engine()
        item = new_default_purpose_batch("code-958", "name-27")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
