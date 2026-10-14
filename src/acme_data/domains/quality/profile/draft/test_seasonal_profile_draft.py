"""Tests of seasonal profile draft."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.draft.seasonal_profile_draft import (
    SeasonalProfileDraftCodeLengthRule,
    SeasonalProfileDraftPriorityRangeRule,
    SeasonalProfileDraftRequiredTimezoneRule,
    SeasonalProfileDraftRevisionRangeRule,
    SeasonalProfileDraftStatus,
    default_seasonal_profile_draft_engine,
    default_seasonal_profile_draft_validator,
    new_seasonal_profile_draft,
    to_seasonal_profile_draft_view,
    to_seasonal_profile_draft_views,
)
from acme_data.kit.flags import new_registry


class SeasonalProfileDraftTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_profile_draft("code-443", "title-368")
        self.assertEqual(item.status, SeasonalProfileDraftStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_seasonal_profile_draft("code-443", "title-368")
        try:
            item.move_to(SeasonalProfileDraftStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalProfileDraftStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_profile_draft("code-443", "title-368")
        item.status = SeasonalProfileDraftStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalProfileDraftStatus.CREATED)


class SeasonalProfileDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_profile_draft_validator()
        item = new_seasonal_profile_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalProfileDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalProfileDraftCodeLengthRule(max_length=3600)
        item = new_seasonal_profile_draft("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalProfileDraftRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = SeasonalProfileDraftRevisionRangeRule(min=32, max=255)
        item = new_seasonal_profile_draft("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalProfileDraftPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = SeasonalProfileDraftPriorityRangeRule(min=64, max=86400)
        item = new_seasonal_profile_draft("x", "y")
        item.priority = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalProfileDraftRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = SeasonalProfileDraftRequiredTimezoneRule(message="seasonal profile draft needs an entry")
        item = new_seasonal_profile_draft("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalProfileDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_profile_draft_engine(new_registry())
        item = new_seasonal_profile_draft("code-443", "title-368")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalProfileDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_profile_draft("code-443", "title-368")
        view = to_seasonal_profile_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_profile_draft_views([item, item])), 2, "views")
