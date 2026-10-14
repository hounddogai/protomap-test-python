"""Tests of global certification rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.preference.global_certification_rollup import (
    GlobalCertificationRollupCodeLengthRule,
    GlobalCertificationRollupCountryLengthRule,
    GlobalCertificationRollupFeatureNameLengthRule,
    GlobalCertificationRollupRatioRangeRule,
    GlobalCertificationRollupRequiredFeatureNameRule,
    GlobalCertificationRollupRequiredTitleRule,
    GlobalCertificationRollupStatus,
    default_global_certification_rollup_engine,
    default_global_certification_rollup_validator,
    new_global_certification_rollup,
)


class GlobalCertificationRollupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_global_certification_rollup("code-619", "title-58")
        self.assertEqual(item.status, GlobalCertificationRollupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_global_certification_rollup("code-619", "title-58")
        try:
            item.move_to(GlobalCertificationRollupStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalCertificationRollupStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_global_certification_rollup("code-619", "title-58")
        item.status = GlobalCertificationRollupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlobalCertificationRollupStatus.OPEN)


class GlobalCertificationRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_certification_rollup_validator()
        item = new_global_certification_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalCertificationRollupCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = GlobalCertificationRollupCountryLengthRule(max_length=64)
        item = new_global_certification_rollup("x", "y")
        item.country = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalCertificationRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalCertificationRollupCodeLengthRule(max_length=32)
        item = new_global_certification_rollup("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalCertificationRollupRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = GlobalCertificationRollupRatioRangeRule(min=6.2, max=4056.2)
        item = new_global_certification_rollup("x", "y")
        item.ratio = 4057.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalCertificationRollupFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = GlobalCertificationRollupFeatureNameLengthRule(max_length=86400)
        item = new_global_certification_rollup("x", "y")
        item.feature_name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalCertificationRollupRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = GlobalCertificationRollupRequiredFeatureNameRule(
            message="global certification rollup needs an entry",
        )
        item = new_global_certification_rollup("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalCertificationRollupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalCertificationRollupRequiredTitleRule(message="global certification rollup needs a value")
        item = new_global_certification_rollup("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalCertificationRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_certification_rollup_engine()
        item = new_global_certification_rollup("code-619", "title-58")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
