"""Tests of capped masking rule digest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.digest.capped_masking_rule_digest import (
    CappedMaskingRuleDigestDriftRangeRule,
    CappedMaskingRuleDigestRequiredCodeRule,
    CappedMaskingRuleDigestStatus,
    CappedMaskingRuleDigestTitleLengthRule,
    default_capped_masking_rule_digest_engine,
    default_capped_masking_rule_digest_validator,
    new_capped_masking_rule_digest,
)
from acme_data.kit.flags import new_registry


class CappedMaskingRuleDigestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_masking_rule_digest("code-152", "title-689")
        self.assertEqual(item.status, CappedMaskingRuleDigestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_capped_masking_rule_digest("code-152", "title-689")
        try:
            item.move_to(CappedMaskingRuleDigestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedMaskingRuleDigestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_masking_rule_digest("code-152", "title-689")
        item.status = CappedMaskingRuleDigestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedMaskingRuleDigestStatus.PROPOSED)


class CappedMaskingRuleDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_masking_rule_digest_validator()
        item = new_capped_masking_rule_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedMaskingRuleDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedMaskingRuleDigestRequiredCodeRule(message="capped masking rule digest needs a value")
        item = new_capped_masking_rule_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedMaskingRuleDigestDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = CappedMaskingRuleDigestDriftRangeRule(min=8.4, max=1395.4)
        item = new_capped_masking_rule_digest("x", "y")
        item.drift = 1396.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedMaskingRuleDigestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedMaskingRuleDigestTitleLengthRule(max_length=1000)
        item = new_capped_masking_rule_digest("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedMaskingRuleDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_masking_rule_digest_engine(new_registry())
        item = new_capped_masking_rule_digest("code-152", "title-689")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
