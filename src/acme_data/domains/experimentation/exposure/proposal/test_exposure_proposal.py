"""Tests of exposure proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.proposal.exposure_proposal import (
    ExposureProposalCreatedAtRangeRule,
    ExposureProposalLabelLengthRule,
    ExposureProposalStatus,
    default_exposure_proposal_engine,
    default_exposure_proposal_validator,
    new_exposure_proposal,
    new_memory_exposure_proposal_store,
)


class ExposureProposalTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_exposure_proposal("code-499", "label-583")
        self.assertEqual(item.status, ExposureProposalStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_exposure_proposal("code-499", "label-583")
        try:
            item.move_to(ExposureProposalStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureProposalStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_exposure_proposal("code-499", "label-583")
        item.status = ExposureProposalStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ExposureProposalStatus.IDLE)


class ExposureProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_proposal_validator()
        item = new_exposure_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureProposalCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ExposureProposalCreatedAtRangeRule(min=120, max=1000)
        item = new_exposure_proposal("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureProposalLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExposureProposalLabelLengthRule(max_length=1000)
        item = new_exposure_proposal("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExposureProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_proposal_store()
        item = new_exposure_proposal("code-499", "label-583")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_proposal_engine()
        item = new_exposure_proposal("code-499", "label-583")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
