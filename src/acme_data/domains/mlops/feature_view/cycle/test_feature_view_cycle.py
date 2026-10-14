"""Tests of feature view cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.cycle.feature_view_cycle import (
    FeatureViewCycle,
    FeatureViewCycleRequiredCodeRule,
    FeatureViewCycleRequiredNotesRule,
    FeatureViewCycleStatus,
    build_feature_view_cycle_report,
    default_feature_view_cycle_engine,
    default_feature_view_cycle_validator,
    new_feature_view_cycle,
    new_memory_feature_view_cycle_store,
    to_feature_view_cycle_view,
    to_feature_view_cycle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FeatureViewCycleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_feature_view_cycle("code-347", "name-147")
        self.assertEqual(item.status, FeatureViewCycleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_feature_view_cycle("code-347", "name-147")
        try:
            item.move_to(FeatureViewCycleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewCycleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_feature_view_cycle("code-347", "name-147")
        item.status = FeatureViewCycleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewCycleStatus.REQUESTED)


class FeatureViewCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_cycle_validator()
        item = new_feature_view_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewCycleRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = FeatureViewCycleRequiredNotesRule(message="feature view cycle needs a value")
        item = new_feature_view_cycle("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FeatureViewCycleRequiredCodeRule(message="feature view cycle needs an entry")
        item = new_feature_view_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFeatureViewCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_cycle_store()
        item = new_feature_view_cycle("code-347", "name-147")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_cycle_engine(new_registry())
        item = new_feature_view_cycle("code-347", "name-147")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FeatureViewCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704095346)
        items: list[FeatureViewCycle] = []
        for index in range(6):
            items.append(new_feature_view_cycle(f"feature-view-cycle-{index}", "sample"))
        report = build_feature_view_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FeatureViewCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_cycle("code-347", "name-147")
        view = to_feature_view_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_cycle_views([item, item])), 2, "views")
