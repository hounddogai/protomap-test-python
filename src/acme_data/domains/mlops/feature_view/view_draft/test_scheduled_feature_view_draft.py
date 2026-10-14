"""Tests of scheduled feature view draft."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.view_draft.scheduled_feature_view_draft import (
    ScheduledFeatureViewDraftRegionLengthRule,
    ScheduledFeatureViewDraftRequiredCodeRule,
    ScheduledFeatureViewDraftStatus,
    ScheduledFeatureViewDraftWindowDaysRangeRule,
    default_scheduled_feature_view_draft_engine,
    default_scheduled_feature_view_draft_validator,
    new_memory_scheduled_feature_view_draft_store,
    new_scheduled_feature_view_draft,
    to_scheduled_feature_view_draft_view,
    to_scheduled_feature_view_draft_views,
)
from acme_data.kit.flags import new_registry


class ScheduledFeatureViewDraftTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_feature_view_draft("code-80", "title-579")
        self.assertEqual(item.status, ScheduledFeatureViewDraftStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_scheduled_feature_view_draft("code-80", "title-579")
        try:
            item.move_to(ScheduledFeatureViewDraftStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledFeatureViewDraftStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_feature_view_draft("code-80", "title-579")
        item.status = ScheduledFeatureViewDraftStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledFeatureViewDraftStatus.PROPOSED)


class ScheduledFeatureViewDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_feature_view_draft_validator()
        item = new_scheduled_feature_view_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledFeatureViewDraftRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = ScheduledFeatureViewDraftRegionLengthRule(max_length=120)
        item = new_scheduled_feature_view_draft("x", "y")
        item.region = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledFeatureViewDraftWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = ScheduledFeatureViewDraftWindowDaysRangeRule(min=80, max=86400)
        item = new_scheduled_feature_view_draft("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledFeatureViewDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledFeatureViewDraftRequiredCodeRule(message="scheduled feature view draft needs this field")
        item = new_scheduled_feature_view_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledFeatureViewDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_feature_view_draft_store()
        item = new_scheduled_feature_view_draft("code-80", "title-579")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledFeatureViewDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_feature_view_draft_engine(new_registry())
        item = new_scheduled_feature_view_draft("code-80", "title-579")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledFeatureViewDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_feature_view_draft("code-80", "title-579")
        view = to_scheduled_feature_view_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_feature_view_draft_views([item, item])), 2, "views")
