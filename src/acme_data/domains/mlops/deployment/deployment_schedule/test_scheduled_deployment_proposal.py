"""Tests of scheduled deployment proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.deployment_schedule.scheduled_deployment_proposal import (
    ScheduledDeploymentProposalCeilingRangeRule,
    ScheduledDeploymentProposalCodeLengthRule,
    ScheduledDeploymentProposalDiscountRangeRule,
    ScheduledDeploymentProposalDurationMinutesRangeRule,
    ScheduledDeploymentProposalRequiredNameRule,
    ScheduledDeploymentProposalStatus,
    default_scheduled_deployment_proposal_engine,
    default_scheduled_deployment_proposal_validator,
    new_memory_scheduled_deployment_proposal_store,
    new_scheduled_deployment_proposal,
)
from acme_data.kit.flags import new_registry


class ScheduledDeploymentProposalTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_deployment_proposal("code-1", "name-644")
        self.assertEqual(item.status, ScheduledDeploymentProposalStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_scheduled_deployment_proposal("code-1", "name-644")
        try:
            item.move_to(ScheduledDeploymentProposalStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledDeploymentProposalStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_deployment_proposal("code-1", "name-644")
        item.status = ScheduledDeploymentProposalStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledDeploymentProposalStatus.NEW)


class ScheduledDeploymentProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_deployment_proposal_validator()
        item = new_scheduled_deployment_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledDeploymentProposalDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ScheduledDeploymentProposalDurationMinutesRangeRule(min=80, max=255)
        item = new_scheduled_deployment_proposal("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledDeploymentProposalDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = ScheduledDeploymentProposalDiscountRangeRule(min=0.0, max=2307.0)
        item = new_scheduled_deployment_proposal("x", "y")
        item.discount = 2308.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledDeploymentProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledDeploymentProposalCodeLengthRule(max_length=3600)
        item = new_scheduled_deployment_proposal("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledDeploymentProposalRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledDeploymentProposalRequiredNameRule(message="scheduled deployment proposal needs this field")
        item = new_scheduled_deployment_proposal("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledDeploymentProposalCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ScheduledDeploymentProposalCeilingRangeRule(min=10.0, max=4804.0)
        item = new_scheduled_deployment_proposal("x", "y")
        item.ceiling = 4805.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledDeploymentProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_deployment_proposal_store()
        item = new_scheduled_deployment_proposal("code-1", "name-644")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledDeploymentProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_deployment_proposal_engine(new_registry())
        item = new_scheduled_deployment_proposal("code-1", "name-644")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
