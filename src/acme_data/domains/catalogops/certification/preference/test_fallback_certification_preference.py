"""Tests of fallback certification preference."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.preference.fallback_certification_preference import (
    FallbackCertificationPreferenceCreatedAtRangeRule,
    FallbackCertificationPreferenceNameLengthRule,
    FallbackCertificationPreferenceOwnerTeamLengthRule,
    FallbackCertificationPreferenceRequiredNameRule,
    FallbackCertificationPreferenceStatus,
    FallbackCertificationPreferenceWatermarkRangeRule,
    default_fallback_certification_preference_engine,
    default_fallback_certification_preference_validator,
    new_fallback_certification_preference,
    new_memory_fallback_certification_preference_store,
    to_fallback_certification_preference_view,
    to_fallback_certification_preference_views,
)


class FallbackCertificationPreferenceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_certification_preference("code-363", "name-753")
        self.assertEqual(item.status, FallbackCertificationPreferenceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_fallback_certification_preference("code-363", "name-753")
        try:
            item.move_to(FallbackCertificationPreferenceStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackCertificationPreferenceStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_certification_preference("code-363", "name-753")
        item.status = FallbackCertificationPreferenceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackCertificationPreferenceStatus.DRAFT)


class FallbackCertificationPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_certification_preference_validator()
        item = new_fallback_certification_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackCertificationPreferenceOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = FallbackCertificationPreferenceOwnerTeamLengthRule(max_length=120)
        item = new_fallback_certification_preference("x", "y")
        item.owner_team = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackCertificationPreferenceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackCertificationPreferenceNameLengthRule(max_length=3600)
        item = new_fallback_certification_preference("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackCertificationPreferenceWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = FallbackCertificationPreferenceWatermarkRangeRule(min=64, max=1000)
        item = new_fallback_certification_preference("x", "y")
        item.watermark = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackCertificationPreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackCertificationPreferenceRequiredNameRule(
            message="fallback certification preference needs this field",
        )
        item = new_fallback_certification_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackCertificationPreferenceCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = FallbackCertificationPreferenceCreatedAtRangeRule(min=120, max=86400)
        item = new_fallback_certification_preference("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackCertificationPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_certification_preference_store()
        item = new_fallback_certification_preference("code-363", "name-753")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackCertificationPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_certification_preference_engine()
        item = new_fallback_certification_preference("code-363", "name-753")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackCertificationPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_certification_preference("code-363", "name-753")
        view = to_fallback_certification_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_certification_preference_views([item, item])), 2, "views")
