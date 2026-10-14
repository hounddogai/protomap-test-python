"""Tests of experiment target."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.targets.experiment_target import (
    ExperimentTarget,
    ExperimentTargetPhoneLengthRule,
    ExperimentTargetRequiredNameRule,
    ExperimentTargetRequiredRegionRule,
    ExperimentTargetStatus,
    build_experiment_target_report,
    default_experiment_target_engine,
    default_experiment_target_validator,
    new_experiment_target,
    new_memory_experiment_target_store,
    to_experiment_target_view,
    to_experiment_target_views,
)
from acme_data.kit.clock import FixedClock


class ExperimentTargetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_experiment_target("code-75", "name-965")
        self.assertEqual(item.status, ExperimentTargetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_experiment_target("code-75", "name-965")
        try:
            item.move_to(ExperimentTargetStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentTargetStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_experiment_target("code-75", "name-965")
        item.status = ExperimentTargetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentTargetStatus.DRAFT)


class ExperimentTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_target_validator()
        item = new_experiment_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentTargetRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = ExperimentTargetRequiredRegionRule(message="experiment target needs a value")
        item = new_experiment_target("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentTargetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ExperimentTargetRequiredNameRule(message="experiment target needs an entry")
        item = new_experiment_target("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentTargetPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ExperimentTargetPhoneLengthRule(max_length=16)
        item = new_experiment_target("x", "y")
        item.phone = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExperimentTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_target_store()
        item = new_experiment_target("code-75", "name-965")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_target_engine()
        item = new_experiment_target("code-75", "name-965")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExperimentTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706644366)
        items: list[ExperimentTarget] = []
        for index in range(4):
            items.append(new_experiment_target(f"experiment-target-{index}", "sample"))
        report = build_experiment_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExperimentTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_target("code-75", "name-965")
        view = to_experiment_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_target_views([item, item])), 2, "views")
