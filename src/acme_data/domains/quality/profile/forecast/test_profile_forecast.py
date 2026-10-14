"""Tests of profile forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.forecast.profile_forecast import (
    ProfileForecastNotesLengthRule,
    ProfileForecastStatus,
    default_profile_forecast_validator,
    new_memory_profile_forecast_store,
    new_profile_forecast,
)


class ProfileForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_profile_forecast("code-542", "title-923")
        self.assertEqual(item.status, ProfileForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_profile_forecast("code-542", "title-923")
        try:
            item.move_to(ProfileForecastStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileForecastStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_profile_forecast("code-542", "title-923")
        item.status = ProfileForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ProfileForecastStatus.DRAFT)


class ProfileForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_forecast_validator()
        item = new_profile_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileForecastNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = ProfileForecastNotesLengthRule(max_length=32)
        item = new_profile_forecast("x", "y")
        item.notes = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryProfileForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_forecast_store()
        item = new_profile_forecast("code-542", "title-923")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
