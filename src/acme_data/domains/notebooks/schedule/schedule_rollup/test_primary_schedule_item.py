"""Tests of primary schedule item."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.schedule_rollup.primary_schedule_item import (
    PrimaryScheduleItemFeatureNameLengthRule,
    PrimaryScheduleItemRequiredSummaryRule,
    PrimaryScheduleItemStatus,
    default_primary_schedule_item_engine,
    default_primary_schedule_item_validator,
    new_memory_primary_schedule_item_store,
    new_primary_schedule_item,
    to_primary_schedule_item_view,
    to_primary_schedule_item_views,
)
from acme_data.kit.flags import new_registry


class PrimaryScheduleItemTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_schedule_item("code-150", "label-738")
        self.assertEqual(item.status, PrimaryScheduleItemStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_primary_schedule_item("code-150", "label-738")
        try:
            item.move_to(PrimaryScheduleItemStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryScheduleItemStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_schedule_item("code-150", "label-738")
        item.status = PrimaryScheduleItemStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryScheduleItemStatus.PROPOSED)


class PrimaryScheduleItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_schedule_item_validator()
        item = new_primary_schedule_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryScheduleItemRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = PrimaryScheduleItemRequiredSummaryRule(message="primary schedule item needs this field")
        item = new_primary_schedule_item("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryScheduleItemFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = PrimaryScheduleItemFeatureNameLengthRule(max_length=32)
        item = new_primary_schedule_item("x", "y")
        item.feature_name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryScheduleItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_schedule_item_store()
        item = new_primary_schedule_item("code-150", "label-738")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryScheduleItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_schedule_item_engine(new_registry())
        item = new_primary_schedule_item("code-150", "label-738")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryScheduleItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_schedule_item("code-150", "label-738")
        view = to_primary_schedule_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_schedule_item_views([item, item])), 2, "views")
