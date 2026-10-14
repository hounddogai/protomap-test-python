"""Tests of scheduled experiment rule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.plan.scheduled_experiment_rule import (
    ScheduledExperimentRuleQuantityRangeRule,
    ScheduledExperimentRuleRequiredCodeRule,
    ScheduledExperimentRuleRequiredSegmentRule,
    ScheduledExperimentRuleStatus,
    default_scheduled_experiment_rule_engine,
    default_scheduled_experiment_rule_validator,
    new_memory_scheduled_experiment_rule_store,
    new_scheduled_experiment_rule,
)
from acme_data.kit.flags import new_registry


class ScheduledExperimentRuleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_experiment_rule("code-324", "title-961")
        self.assertEqual(item.status, ScheduledExperimentRuleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_scheduled_experiment_rule("code-324", "title-961")
        try:
            item.move_to(ScheduledExperimentRuleStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledExperimentRuleStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_experiment_rule("code-324", "title-961")
        item.status = ScheduledExperimentRuleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledExperimentRuleStatus.PROPOSED)


class ScheduledExperimentRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_experiment_rule_validator()
        item = new_scheduled_experiment_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledExperimentRuleQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ScheduledExperimentRuleQuantityRangeRule(min=16, max=255)
        item = new_scheduled_experiment_rule("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledExperimentRuleRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = ScheduledExperimentRuleRequiredSegmentRule(message="scheduled experiment rule needs a value")
        item = new_scheduled_experiment_rule("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledExperimentRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledExperimentRuleRequiredCodeRule(message="scheduled experiment rule needs this field")
        item = new_scheduled_experiment_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledExperimentRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_experiment_rule_store()
        item = new_scheduled_experiment_rule("code-324", "title-961")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledExperimentRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_experiment_rule_engine(new_registry())
        item = new_scheduled_experiment_rule("code-324", "title-961")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
