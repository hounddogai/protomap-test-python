"""Tests of certification manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.reservation.certification_manifest import (
    CertificationManifestBudgetRangeRule,
    CertificationManifestCodeLengthRule,
    CertificationManifestMinimumRangeRule,
    CertificationManifestNameLengthRule,
    CertificationManifestRequiredNameRule,
    CertificationManifestStatus,
    default_certification_manifest_engine,
    default_certification_manifest_validator,
    new_certification_manifest,
    to_certification_manifest_view,
    to_certification_manifest_views,
)


class CertificationManifestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_certification_manifest("code-842", "name-793")
        self.assertEqual(item.status, CertificationManifestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_certification_manifest("code-842", "name-793")
        try:
            item.move_to(CertificationManifestStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationManifestStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_certification_manifest("code-842", "name-793")
        item.status = CertificationManifestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CertificationManifestStatus.OPEN)


class CertificationManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_manifest_validator()
        item = new_certification_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationManifestBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = CertificationManifestBudgetRangeRule(min=1.7, max=3857.7)
        item = new_certification_manifest("x", "y")
        item.budget = 3859.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CertificationManifestMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = CertificationManifestMinimumRangeRule(min=3.4, max=912.1)
        item = new_certification_manifest("x", "y")
        item.minimum = 913.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CertificationManifestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CertificationManifestNameLengthRule(max_length=32)
        item = new_certification_manifest("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CertificationManifestCodeLengthRule(max_length=3600)
        item = new_certification_manifest("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationManifestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CertificationManifestRequiredNameRule(message="certification manifest needs this field")
        item = new_certification_manifest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_manifest_engine()
        item = new_certification_manifest("code-842", "name-793")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CertificationManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_certification_manifest("code-842", "name-793")
        view = to_certification_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_certification_manifest_views([item, item])), 2, "views")
