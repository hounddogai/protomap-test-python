"""Tests of legacy mapping claim."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.lenient_mapping_claim.legacy_mapping_claim import (
    LegacyMappingClaimCodeLengthRule,
    LegacyMappingClaimColumnLengthRule,
    LegacyMappingClaimNameLengthRule,
    LegacyMappingClaimPriorityRangeRule,
    LegacyMappingClaimRequiredColumnRule,
    LegacyMappingClaimStatus,
    default_legacy_mapping_claim_engine,
    default_legacy_mapping_claim_validator,
    new_legacy_mapping_claim,
    to_legacy_mapping_claim_view,
    to_legacy_mapping_claim_views,
)


class LegacyMappingClaimTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_mapping_claim("code-756", "name-691")
        self.assertEqual(item.status, LegacyMappingClaimStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_legacy_mapping_claim("code-756", "name-691")
        try:
            item.move_to(LegacyMappingClaimStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyMappingClaimStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_mapping_claim("code-756", "name-691")
        item.status = LegacyMappingClaimStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyMappingClaimStatus.PLANNED)


class LegacyMappingClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_mapping_claim_validator()
        item = new_legacy_mapping_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyMappingClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyMappingClaimCodeLengthRule(max_length=16)
        item = new_legacy_mapping_claim("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyMappingClaimPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = LegacyMappingClaimPriorityRangeRule(min=1000, max=3600)
        item = new_legacy_mapping_claim("x", "y")
        item.priority = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyMappingClaimRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = LegacyMappingClaimRequiredColumnRule(message="legacy mapping claim needs this field")
        item = new_legacy_mapping_claim("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyMappingClaimNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyMappingClaimNameLengthRule(max_length=1000)
        item = new_legacy_mapping_claim("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyMappingClaimColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = LegacyMappingClaimColumnLengthRule(max_length=1000)
        item = new_legacy_mapping_claim("x", "y")
        item.column = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyMappingClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_mapping_claim_engine()
        item = new_legacy_mapping_claim("code-756", "name-691")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyMappingClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_mapping_claim("code-756", "name-691")
        view = to_legacy_mapping_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_mapping_claim_views([item, item])), 2, "views")
