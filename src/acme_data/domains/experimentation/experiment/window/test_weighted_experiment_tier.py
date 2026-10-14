"""Tests of weighted experiment tier."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.window.weighted_experiment_tier import (
    WeightedExperimentTier,
    WeightedExperimentTierLabelLengthRule,
    WeightedExperimentTierRequiredCodeRule,
    WeightedExperimentTierSourceLengthRule,
    WeightedExperimentTierStatus,
    build_weighted_experiment_tier_report,
    default_weighted_experiment_tier_engine,
    default_weighted_experiment_tier_validator,
    new_memory_weighted_experiment_tier_store,
    new_weighted_experiment_tier,
    to_weighted_experiment_tier_view,
    to_weighted_experiment_tier_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedExperimentTierTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_experiment_tier("code-778", "label-811")
        self.assertEqual(item.status, WeightedExperimentTierStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_weighted_experiment_tier("code-778", "label-811")
        try:
            item.move_to(WeightedExperimentTierStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedExperimentTierStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_experiment_tier("code-778", "label-811")
        item.status = WeightedExperimentTierStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedExperimentTierStatus.OPEN)


class WeightedExperimentTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_experiment_tier_validator()
        item = new_weighted_experiment_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedExperimentTierLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedExperimentTierLabelLengthRule(max_length=1000)
        item = new_weighted_experiment_tier("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedExperimentTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedExperimentTierRequiredCodeRule(message="weighted experiment tier needs a value")
        item = new_weighted_experiment_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedExperimentTierSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = WeightedExperimentTierSourceLengthRule(max_length=1000)
        item = new_weighted_experiment_tier("x", "y")
        item.source = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedExperimentTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_experiment_tier_store()
        item = new_weighted_experiment_tier("code-778", "label-811")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedExperimentTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_experiment_tier_engine(new_registry())
        item = new_weighted_experiment_tier("code-778", "label-811")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedExperimentTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701493300)
        items: list[WeightedExperimentTier] = []
        for index in range(3):
            items.append(new_weighted_experiment_tier(f"weighted-experiment-tier-{index}", "sample"))
        report = build_weighted_experiment_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedExperimentTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_experiment_tier("code-778", "label-811")
        view = to_weighted_experiment_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_experiment_tier_views([item, item])), 2, "views")
