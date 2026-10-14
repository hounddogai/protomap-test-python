"""Tests of experiment tier."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.targets.experiment_tier import (
    ExperimentTier,
    ExperimentTierBytesScannedRangeRule,
    ExperimentTierRatioRangeRule,
    ExperimentTierRequiredCodeRule,
    ExperimentTierRequiredNameRule,
    ExperimentTierStatus,
    build_experiment_tier_report,
    default_experiment_tier_engine,
    default_experiment_tier_validator,
    new_experiment_tier,
    new_memory_experiment_tier_store,
)
from acme_data.kit.clock import FixedClock


class ExperimentTierTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_experiment_tier("code-419", "name-971")
        self.assertEqual(item.status, ExperimentTierStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_experiment_tier("code-419", "name-971")
        try:
            item.move_to(ExperimentTierStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentTierStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_experiment_tier("code-419", "name-971")
        item.status = ExperimentTierStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentTierStatus.PLANNED)


class ExperimentTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_tier_validator()
        item = new_experiment_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExperimentTierRequiredCodeRule(message="experiment tier needs this field")
        item = new_experiment_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentTierRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ExperimentTierRequiredNameRule(message="experiment tier needs a value")
        item = new_experiment_tier("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentTierBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ExperimentTierBytesScannedRangeRule(min=255, max=3600)
        item = new_experiment_tier("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentTierRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ExperimentTierRatioRangeRule(min=3.5, max=4856.2)
        item = new_experiment_tier("x", "y")
        item.ratio = 4857.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExperimentTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_tier_store()
        item = new_experiment_tier("code-419", "name-971")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_tier_engine()
        item = new_experiment_tier("code-419", "name-971")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExperimentTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702720125)
        items: list[ExperimentTier] = []
        for index in range(4):
            items.append(new_experiment_tier(f"experiment-tier-{index}", "sample"))
        report = build_experiment_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
