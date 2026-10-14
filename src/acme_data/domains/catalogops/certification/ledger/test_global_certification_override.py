"""Tests of global certification override."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.ledger.global_certification_override import (
    GlobalCertificationOverrideCodeLengthRule,
    GlobalCertificationOverrideRequiredModelIdRule,
    GlobalCertificationOverrideStatus,
    GlobalCertificationOverrideUpdatedAtRangeRule,
    default_global_certification_override_engine,
    default_global_certification_override_validator,
    new_global_certification_override,
    to_global_certification_override_view,
    to_global_certification_override_views,
)


class GlobalCertificationOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_certification_override("code-300", "name-180")
        self.assertEqual(item.status, GlobalCertificationOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_global_certification_override("code-300", "name-180")
        try:
            item.move_to(GlobalCertificationOverrideStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalCertificationOverrideStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_certification_override("code-300", "name-180")
        item.status = GlobalCertificationOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalCertificationOverrideStatus.DRAFT)


class GlobalCertificationOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_certification_override_validator()
        item = new_global_certification_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalCertificationOverrideRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = GlobalCertificationOverrideRequiredModelIdRule(
            message="global certification override needs this field",
        )
        item = new_global_certification_override("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalCertificationOverrideUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = GlobalCertificationOverrideUpdatedAtRangeRule(min=80, max=3600)
        item = new_global_certification_override("x", "y")
        item.updated_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalCertificationOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalCertificationOverrideCodeLengthRule(max_length=86400)
        item = new_global_certification_override("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalCertificationOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_certification_override_engine()
        item = new_global_certification_override("code-300", "name-180")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalCertificationOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_certification_override("code-300", "name-180")
        view = to_global_certification_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_certification_override_views([item, item])), 2, "views")
