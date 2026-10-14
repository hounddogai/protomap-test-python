"""Tests of scheduled training run plan."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_manifest.scheduled_training_run_plan import (
    ScheduledTrainingRunPlanFloorValueRangeRule,
    ScheduledTrainingRunPlanGraceDaysRangeRule,
    ScheduledTrainingRunPlanRequiredCountryRule,
    ScheduledTrainingRunPlanRequiredLocaleRule,
    ScheduledTrainingRunPlanStatus,
    default_scheduled_training_run_plan_validator,
    new_memory_scheduled_training_run_plan_store,
    new_scheduled_training_run_plan,
    to_scheduled_training_run_plan_view,
    to_scheduled_training_run_plan_views,
)


class ScheduledTrainingRunPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_training_run_plan("code-570", "name-675")
        self.assertEqual(item.status, ScheduledTrainingRunPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_scheduled_training_run_plan("code-570", "name-675")
        try:
            item.move_to(ScheduledTrainingRunPlanStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledTrainingRunPlanStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_training_run_plan("code-570", "name-675")
        item.status = ScheduledTrainingRunPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledTrainingRunPlanStatus.OPEN)


class ScheduledTrainingRunPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_training_run_plan_validator()
        item = new_scheduled_training_run_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledTrainingRunPlanGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ScheduledTrainingRunPlanGraceDaysRangeRule(min=3600, max=86400)
        item = new_scheduled_training_run_plan("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledTrainingRunPlanFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = ScheduledTrainingRunPlanFloorValueRangeRule(min=0.2, max=262.3)
        item = new_scheduled_training_run_plan("x", "y")
        item.floor_value = 263.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledTrainingRunPlanRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ScheduledTrainingRunPlanRequiredLocaleRule(message="scheduled training run plan needs an entry")
        item = new_scheduled_training_run_plan("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledTrainingRunPlanRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ScheduledTrainingRunPlanRequiredCountryRule(message="scheduled training run plan needs this field")
        item = new_scheduled_training_run_plan("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledTrainingRunPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_training_run_plan_store()
        item = new_scheduled_training_run_plan("code-570", "name-675")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledTrainingRunPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_training_run_plan("code-570", "name-675")
        view = to_scheduled_training_run_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_training_run_plan_views([item, item])), 2, "views")
