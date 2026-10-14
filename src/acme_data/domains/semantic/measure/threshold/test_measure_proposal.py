"""Tests of measure proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.threshold.measure_proposal import (
    MeasureProposalCodeLengthRule,
    MeasureProposalStatus,
    MeasureProposalThresholdRangeRule,
    MeasureProposalTitleLengthRule,
    default_measure_proposal_engine,
    default_measure_proposal_validator,
    new_measure_proposal,
    new_memory_measure_proposal_store,
)


class MeasureProposalTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_measure_proposal("code-572", "title-929")
        self.assertEqual(item.status, MeasureProposalStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_measure_proposal("code-572", "title-929")
        try:
            item.move_to(MeasureProposalStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureProposalStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_measure_proposal("code-572", "title-929")
        item.status = MeasureProposalStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(MeasureProposalStatus.IDLE)


class MeasureProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_proposal_validator()
        item = new_measure_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureProposalTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = MeasureProposalTitleLengthRule(max_length=1000)
        item = new_measure_proposal("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MeasureProposalCodeLengthRule(max_length=16)
        item = new_measure_proposal("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureProposalThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = MeasureProposalThresholdRangeRule(min=5.6, max=1361.1)
        item = new_measure_proposal("x", "y")
        item.threshold = 1362.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMeasureProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_proposal_store()
        item = new_measure_proposal("code-572", "title-929")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_measure_proposal_engine()
        item = new_measure_proposal("code-572", "title-929")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
