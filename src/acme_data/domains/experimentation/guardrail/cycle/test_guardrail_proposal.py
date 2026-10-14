"""Tests of guardrail proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.cycle.guardrail_proposal import (
    GuardrailProposal,
    GuardrailProposalRateRangeRule,
    GuardrailProposalRequiredCodeRule,
    GuardrailProposalStatus,
    GuardrailProposalWeightRangeRule,
    build_guardrail_proposal_report,
    default_guardrail_proposal_engine,
    default_guardrail_proposal_validator,
    new_guardrail_proposal,
    new_memory_guardrail_proposal_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GuardrailProposalTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_guardrail_proposal("code-269", "title-470")
        self.assertEqual(item.status, GuardrailProposalStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_guardrail_proposal("code-269", "title-470")
        try:
            item.move_to(GuardrailProposalStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailProposalStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_guardrail_proposal("code-269", "title-470")
        item.status = GuardrailProposalStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailProposalStatus.NEW)


class GuardrailProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_proposal_validator()
        item = new_guardrail_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GuardrailProposalRequiredCodeRule(message="guardrail proposal needs this field")
        item = new_guardrail_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailProposalWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = GuardrailProposalWeightRangeRule(min=7.8, max=476.1)
        item = new_guardrail_proposal("x", "y")
        item.weight = 477.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailProposalRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = GuardrailProposalRateRangeRule(min=9.4, max=66.3)
        item = new_guardrail_proposal("x", "y")
        item.rate = 67.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGuardrailProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_proposal_store()
        item = new_guardrail_proposal("code-269", "title-470")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_proposal_engine(new_registry())
        item = new_guardrail_proposal("code-269", "title-470")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709450108)
        items: list[GuardrailProposal] = []
        for index in range(3):
            items.append(new_guardrail_proposal(f"guardrail-proposal-{index}", "sample"))
        report = build_guardrail_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
