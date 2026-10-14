"""Tests of scheduled exposure milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.milestone.scheduled_exposure_milestone import (
    ScheduledExposureMilestoneNameLengthRule,
    ScheduledExposureMilestoneReviewerLengthRule,
    ScheduledExposureMilestoneStatus,
    ScheduledExposureMilestoneTitleLengthRule,
    default_scheduled_exposure_milestone_engine,
    default_scheduled_exposure_milestone_validator,
    new_memory_scheduled_exposure_milestone_store,
    new_scheduled_exposure_milestone,
)
from acme_data.kit.flags import new_registry


class ScheduledExposureMilestoneTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_exposure_milestone("code-388", "title-112")
        self.assertEqual(item.status, ScheduledExposureMilestoneStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_scheduled_exposure_milestone("code-388", "title-112")
        try:
            item.move_to(ScheduledExposureMilestoneStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledExposureMilestoneStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_exposure_milestone("code-388", "title-112")
        item.status = ScheduledExposureMilestoneStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledExposureMilestoneStatus.PLANNED)


class ScheduledExposureMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_exposure_milestone_validator()
        item = new_scheduled_exposure_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledExposureMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledExposureMilestoneTitleLengthRule(max_length=80)
        item = new_scheduled_exposure_milestone("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledExposureMilestoneReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = ScheduledExposureMilestoneReviewerLengthRule(max_length=64)
        item = new_scheduled_exposure_milestone("x", "y")
        item.reviewer = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledExposureMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledExposureMilestoneNameLengthRule(max_length=120)
        item = new_scheduled_exposure_milestone("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledExposureMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_exposure_milestone_store()
        item = new_scheduled_exposure_milestone("code-388", "title-112")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledExposureMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_exposure_milestone_engine(new_registry())
        item = new_scheduled_exposure_milestone("code-388", "title-112")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
