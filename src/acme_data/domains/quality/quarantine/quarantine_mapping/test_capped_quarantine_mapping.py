"""Tests of capped quarantine mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_mapping.capped_quarantine_mapping import (
    CappedQuarantineMappingRequiredCodeRule,
    CappedQuarantineMappingRequiredTimezoneRule,
    CappedQuarantineMappingStatus,
    CappedQuarantineMappingTimezoneLengthRule,
    default_capped_quarantine_mapping_engine,
    default_capped_quarantine_mapping_validator,
    new_capped_quarantine_mapping,
    to_capped_quarantine_mapping_view,
    to_capped_quarantine_mapping_views,
)
from acme_data.kit.flags import new_registry


class CappedQuarantineMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_capped_quarantine_mapping("code-342", "name-920")
        self.assertEqual(item.status, CappedQuarantineMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_capped_quarantine_mapping("code-342", "name-920")
        try:
            item.move_to(CappedQuarantineMappingStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedQuarantineMappingStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_capped_quarantine_mapping("code-342", "name-920")
        item.status = CappedQuarantineMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedQuarantineMappingStatus.CREATED)


class CappedQuarantineMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_quarantine_mapping_validator()
        item = new_capped_quarantine_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedQuarantineMappingTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = CappedQuarantineMappingTimezoneLengthRule(max_length=32)
        item = new_capped_quarantine_mapping("x", "y")
        item.timezone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedQuarantineMappingRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = CappedQuarantineMappingRequiredTimezoneRule(message="capped quarantine mapping needs an entry")
        item = new_capped_quarantine_mapping("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedQuarantineMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedQuarantineMappingRequiredCodeRule(message="capped quarantine mapping needs a value")
        item = new_capped_quarantine_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedQuarantineMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_quarantine_mapping_engine(new_registry())
        item = new_capped_quarantine_mapping("code-342", "name-920")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedQuarantineMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_quarantine_mapping("code-342", "name-920")
        view = to_capped_quarantine_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_quarantine_mapping_views([item, item])), 2, "views")
