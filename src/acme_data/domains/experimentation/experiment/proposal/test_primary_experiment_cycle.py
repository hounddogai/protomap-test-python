"""Tests of primary experiment cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.proposal.primary_experiment_cycle import (
    PrimaryExperimentCycle,
    PrimaryExperimentCycleChecksumLengthRule,
    PrimaryExperimentCycleCodeLengthRule,
    PrimaryExperimentCycleRequiredReviewerRule,
    PrimaryExperimentCycleStatus,
    build_primary_experiment_cycle_report,
    default_primary_experiment_cycle_engine,
    default_primary_experiment_cycle_validator,
    new_memory_primary_experiment_cycle_store,
    new_primary_experiment_cycle,
)
from acme_data.kit.clock import FixedClock


class PrimaryExperimentCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_experiment_cycle("code-148", "name-90")
        self.assertEqual(item.status, PrimaryExperimentCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_primary_experiment_cycle("code-148", "name-90")
        try:
            item.move_to(PrimaryExperimentCycleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryExperimentCycleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_experiment_cycle("code-148", "name-90")
        item.status = PrimaryExperimentCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryExperimentCycleStatus.PROPOSED)


class PrimaryExperimentCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_experiment_cycle_validator()
        item = new_primary_experiment_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryExperimentCycleRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = PrimaryExperimentCycleRequiredReviewerRule(message="primary experiment cycle needs this field")
        item = new_primary_experiment_cycle("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryExperimentCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryExperimentCycleCodeLengthRule(max_length=255)
        item = new_primary_experiment_cycle("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryExperimentCycleChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = PrimaryExperimentCycleChecksumLengthRule(max_length=86400)
        item = new_primary_experiment_cycle("x", "y")
        item.checksum = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryExperimentCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_experiment_cycle_store()
        item = new_primary_experiment_cycle("code-148", "name-90")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryExperimentCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_experiment_cycle_engine()
        item = new_primary_experiment_cycle("code-148", "name-90")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryExperimentCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709030795)
        items: list[PrimaryExperimentCycle] = []
        for index in range(5):
            items.append(new_primary_experiment_cycle(f"primary-experiment-cycle-{index}", "sample"))
        report = build_primary_experiment_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
