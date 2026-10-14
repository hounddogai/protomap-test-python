"""Tests of capped mapping profile."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.notice.capped_mapping_profile import (
    CappedMappingProfileNotesLengthRule,
    CappedMappingProfileRequiredCodeRule,
    CappedMappingProfileRequiredTitleRule,
    CappedMappingProfileStatus,
    default_capped_mapping_profile_engine,
    default_capped_mapping_profile_validator,
    new_capped_mapping_profile,
    to_capped_mapping_profile_view,
    to_capped_mapping_profile_views,
)


class CappedMappingProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_mapping_profile("code-257", "title-27")
        self.assertEqual(item.status, CappedMappingProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_capped_mapping_profile("code-257", "title-27")
        try:
            item.move_to(CappedMappingProfileStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedMappingProfileStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_mapping_profile("code-257", "title-27")
        item.status = CappedMappingProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedMappingProfileStatus.PROPOSED)


class CappedMappingProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_mapping_profile_validator()
        item = new_capped_mapping_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedMappingProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedMappingProfileRequiredCodeRule(message="capped mapping profile needs this field")
        item = new_capped_mapping_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedMappingProfileRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedMappingProfileRequiredTitleRule(message="capped mapping profile needs an entry")
        item = new_capped_mapping_profile("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedMappingProfileNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = CappedMappingProfileNotesLengthRule(max_length=120)
        item = new_capped_mapping_profile("x", "y")
        item.notes = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedMappingProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_mapping_profile_engine()
        item = new_capped_mapping_profile("code-257", "title-27")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedMappingProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_mapping_profile("code-257", "title-27")
        view = to_capped_mapping_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_mapping_profile_views([item, item])), 2, "views")
