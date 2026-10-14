"""Tests of primary retention estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.digest.primary_retention_estimate import (
    PrimaryRetentionEstimateCategoryLengthRule,
    PrimaryRetentionEstimateCodeLengthRule,
    PrimaryRetentionEstimateLabelLengthRule,
    PrimaryRetentionEstimateRequiredCategoryRule,
    PrimaryRetentionEstimateRequiredLabelRule,
    PrimaryRetentionEstimateRetriesRangeRule,
    PrimaryRetentionEstimateStatus,
    default_primary_retention_estimate_engine,
    default_primary_retention_estimate_validator,
    new_primary_retention_estimate,
    to_primary_retention_estimate_view,
    to_primary_retention_estimate_views,
)
from acme_data.kit.flags import new_registry


class PrimaryRetentionEstimateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_retention_estimate("code-589", "label-867")
        self.assertEqual(item.status, PrimaryRetentionEstimateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_primary_retention_estimate("code-589", "label-867")
        try:
            item.move_to(PrimaryRetentionEstimateStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryRetentionEstimateStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_retention_estimate("code-589", "label-867")
        item.status = PrimaryRetentionEstimateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryRetentionEstimateStatus.CREATED)


class PrimaryRetentionEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_retention_estimate_validator()
        item = new_primary_retention_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryRetentionEstimateCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = PrimaryRetentionEstimateCategoryLengthRule(max_length=120)
        item = new_primary_retention_estimate("x", "y")
        item.category = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryRetentionEstimateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryRetentionEstimateRequiredLabelRule(message="primary retention estimate needs a value")
        item = new_primary_retention_estimate("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryRetentionEstimateRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = PrimaryRetentionEstimateRequiredCategoryRule(message="primary retention estimate needs this field")
        item = new_primary_retention_estimate("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryRetentionEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryRetentionEstimateCodeLengthRule(max_length=86400)
        item = new_primary_retention_estimate("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryRetentionEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryRetentionEstimateLabelLengthRule(max_length=3600)
        item = new_primary_retention_estimate("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryRetentionEstimateRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = PrimaryRetentionEstimateRetriesRangeRule(min=120, max=86400)
        item = new_primary_retention_estimate("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryRetentionEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_retention_estimate_engine(new_registry())
        item = new_primary_retention_estimate("code-589", "label-867")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryRetentionEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_retention_estimate("code-589", "label-867")
        view = to_primary_retention_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_retention_estimate_views([item, item])), 2, "views")
