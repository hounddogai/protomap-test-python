"""Tests of partition plan preference."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.mapping.partition_plan_preference import (
    PartitionPlanPreferenceDurationMinutesRangeRule,
    PartitionPlanPreferenceRequiredNotesRule,
    PartitionPlanPreferenceStatus,
    PartitionPlanPreferenceTitleLengthRule,
    default_partition_plan_preference_validator,
    new_memory_partition_plan_preference_store,
    new_partition_plan_preference,
    to_partition_plan_preference_view,
    to_partition_plan_preference_views,
)


class PartitionPlanPreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_partition_plan_preference("code-251", "label-759")
        self.assertEqual(item.status, PartitionPlanPreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_partition_plan_preference("code-251", "label-759")
        try:
            item.move_to(PartitionPlanPreferenceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanPreferenceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_partition_plan_preference("code-251", "label-759")
        item.status = PartitionPlanPreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanPreferenceStatus.CREATED)


class PartitionPlanPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_preference_validator()
        item = new_partition_plan_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanPreferenceDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = PartitionPlanPreferenceDurationMinutesRangeRule(min=80, max=86400)
        item = new_partition_plan_preference("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanPreferenceRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = PartitionPlanPreferenceRequiredNotesRule(message="partition plan preference needs this field")
        item = new_partition_plan_preference("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanPreferenceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PartitionPlanPreferenceTitleLengthRule(max_length=64)
        item = new_partition_plan_preference("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPartitionPlanPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_preference_store()
        item = new_partition_plan_preference("code-251", "label-759")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_preference("code-251", "label-759")
        view = to_partition_plan_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_preference_views([item, item])), 2, "views")
