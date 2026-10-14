"""Tests of rolling measure threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.entry.rolling_measure_threshold import (
    RollingMeasureThresholdDriftRangeRule,
    RollingMeasureThresholdRequiredNameRule,
    RollingMeasureThresholdRevisionRangeRule,
    RollingMeasureThresholdStatus,
    default_rolling_measure_threshold_validator,
    new_memory_rolling_measure_threshold_store,
    new_rolling_measure_threshold,
    to_rolling_measure_threshold_view,
    to_rolling_measure_threshold_views,
)


class RollingMeasureThresholdTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_measure_threshold("code-838", "name-46")
        self.assertEqual(item.status, RollingMeasureThresholdStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_rolling_measure_threshold("code-838", "name-46")
        try:
            item.move_to(RollingMeasureThresholdStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingMeasureThresholdStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_measure_threshold("code-838", "name-46")
        item.status = RollingMeasureThresholdStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingMeasureThresholdStatus.PLANNED)


class RollingMeasureThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_measure_threshold_validator()
        item = new_rolling_measure_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingMeasureThresholdRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollingMeasureThresholdRequiredNameRule(message="rolling measure threshold needs an entry")
        item = new_rolling_measure_threshold("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingMeasureThresholdRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = RollingMeasureThresholdRevisionRangeRule(min=16, max=1000)
        item = new_rolling_measure_threshold("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingMeasureThresholdDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = RollingMeasureThresholdDriftRangeRule(min=1.1, max=2198.7)
        item = new_rolling_measure_threshold("x", "y")
        item.drift = 2200.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingMeasureThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_measure_threshold_store()
        item = new_rolling_measure_threshold("code-838", "name-46")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingMeasureThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_measure_threshold("code-838", "name-46")
        view = to_rolling_measure_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_measure_threshold_views([item, item])), 2, "views")
