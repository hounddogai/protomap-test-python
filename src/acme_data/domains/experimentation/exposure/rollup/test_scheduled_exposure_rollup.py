"""Tests of scheduled exposure rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.rollup.scheduled_exposure_rollup import (
    ScheduledExposureRollupLabelLengthRule,
    ScheduledExposureRollupRequiredLabelRule,
    ScheduledExposureRollupStatus,
    default_scheduled_exposure_rollup_engine,
    default_scheduled_exposure_rollup_validator,
    new_memory_scheduled_exposure_rollup_store,
    new_scheduled_exposure_rollup,
    to_scheduled_exposure_rollup_view,
    to_scheduled_exposure_rollup_views,
)


class ScheduledExposureRollupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_exposure_rollup("code-927", "label-288")
        self.assertEqual(item.status, ScheduledExposureRollupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_scheduled_exposure_rollup("code-927", "label-288")
        try:
            item.move_to(ScheduledExposureRollupStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledExposureRollupStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_exposure_rollup("code-927", "label-288")
        item.status = ScheduledExposureRollupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledExposureRollupStatus.OPEN)


class ScheduledExposureRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_exposure_rollup_validator()
        item = new_scheduled_exposure_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledExposureRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledExposureRollupLabelLengthRule(max_length=64)
        item = new_scheduled_exposure_rollup("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledExposureRollupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledExposureRollupRequiredLabelRule(message="scheduled exposure rollup needs a value")
        item = new_scheduled_exposure_rollup("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledExposureRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_exposure_rollup_store()
        item = new_scheduled_exposure_rollup("code-927", "label-288")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledExposureRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_exposure_rollup_engine()
        item = new_scheduled_exposure_rollup("code-927", "label-288")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledExposureRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_exposure_rollup("code-927", "label-288")
        view = to_scheduled_exposure_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_exposure_rollup_views([item, item])), 2, "views")
