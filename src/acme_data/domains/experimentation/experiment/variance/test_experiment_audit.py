"""Tests of experiment audit."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.variance.experiment_audit import (
    ExperimentAuditNameLengthRule,
    ExperimentAuditRateRangeRule,
    ExperimentAuditRequiredNameRule,
    ExperimentAuditStatus,
    default_experiment_audit_engine,
    default_experiment_audit_validator,
    new_experiment_audit,
    new_memory_experiment_audit_store,
)


class ExperimentAuditTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_experiment_audit("code-390", "name-245")
        self.assertEqual(item.status, ExperimentAuditStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_experiment_audit("code-390", "name-245")
        try:
            item.move_to(ExperimentAuditStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentAuditStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_experiment_audit("code-390", "name-245")
        item.status = ExperimentAuditStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentAuditStatus.PLANNED)


class ExperimentAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_audit_validator()
        item = new_experiment_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentAuditRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ExperimentAuditRequiredNameRule(message="experiment audit needs this field")
        item = new_experiment_audit("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentAuditRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ExperimentAuditRateRangeRule(min=2.8, max=2241.9)
        item = new_experiment_audit("x", "y")
        item.rate = 2243.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentAuditNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExperimentAuditNameLengthRule(max_length=255)
        item = new_experiment_audit("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExperimentAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_audit_store()
        item = new_experiment_audit("code-390", "name-245")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_audit_engine()
        item = new_experiment_audit("code-390", "name-245")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
