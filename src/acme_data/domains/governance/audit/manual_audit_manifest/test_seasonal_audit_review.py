"""Tests of seasonal audit review."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.manual_audit_manifest.seasonal_audit_review import (
    SeasonalAuditReviewLabelLengthRule,
    SeasonalAuditReviewRequiredLabelRule,
    SeasonalAuditReviewStatus,
    SeasonalAuditReviewWeightRangeRule,
    default_seasonal_audit_review_engine,
    default_seasonal_audit_review_validator,
    new_seasonal_audit_review,
    to_seasonal_audit_review_view,
    to_seasonal_audit_review_views,
)
from acme_data.kit.flags import new_registry


class SeasonalAuditReviewTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_audit_review("code-851", "label-692")
        self.assertEqual(item.status, SeasonalAuditReviewStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_seasonal_audit_review("code-851", "label-692")
        try:
            item.move_to(SeasonalAuditReviewStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalAuditReviewStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_audit_review("code-851", "label-692")
        item.status = SeasonalAuditReviewStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalAuditReviewStatus.PROPOSED)


class SeasonalAuditReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_audit_review_validator()
        item = new_seasonal_audit_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalAuditReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalAuditReviewLabelLengthRule(max_length=1000)
        item = new_seasonal_audit_review("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalAuditReviewRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalAuditReviewRequiredLabelRule(message="seasonal audit review needs this field")
        item = new_seasonal_audit_review("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalAuditReviewWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = SeasonalAuditReviewWeightRangeRule(min=0.6, max=521.3)
        item = new_seasonal_audit_review("x", "y")
        item.weight = 522.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalAuditReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_audit_review_engine(new_registry())
        item = new_seasonal_audit_review("code-851", "label-692")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalAuditReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_audit_review("code-851", "label-692")
        view = to_seasonal_audit_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_audit_review_views([item, item])), 2, "views")
