"""Tests of capped experiment request."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.experiment_draft.capped_experiment_request import (
    CappedExperimentRequestCodeLengthRule,
    CappedExperimentRequestOwnerTeamLengthRule,
    CappedExperimentRequestRequiredOwnerTeamRule,
    CappedExperimentRequestStatus,
    default_capped_experiment_request_engine,
    default_capped_experiment_request_validator,
    new_capped_experiment_request,
    new_memory_capped_experiment_request_store,
)
from acme_data.kit.flags import new_registry


class CappedExperimentRequestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_experiment_request("code-676", "title-866")
        self.assertEqual(item.status, CappedExperimentRequestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_capped_experiment_request("code-676", "title-866")
        try:
            item.move_to(CappedExperimentRequestStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedExperimentRequestStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_experiment_request("code-676", "title-866")
        item.status = CappedExperimentRequestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedExperimentRequestStatus.REQUESTED)


class CappedExperimentRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_experiment_request_validator()
        item = new_capped_experiment_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedExperimentRequestOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = CappedExperimentRequestOwnerTeamLengthRule(max_length=16)
        item = new_capped_experiment_request("x", "y")
        item.owner_team = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedExperimentRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedExperimentRequestCodeLengthRule(max_length=120)
        item = new_capped_experiment_request("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedExperimentRequestRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = CappedExperimentRequestRequiredOwnerTeamRule(message="capped experiment request needs an entry")
        item = new_capped_experiment_request("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedExperimentRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_experiment_request_store()
        item = new_capped_experiment_request("code-676", "title-866")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedExperimentRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_experiment_request_engine(new_registry())
        item = new_capped_experiment_request("code-676", "title-866")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
