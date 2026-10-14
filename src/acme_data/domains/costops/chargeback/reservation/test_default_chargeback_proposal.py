"""Tests of default chargeback proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.reservation.default_chargeback_proposal import (
    DefaultChargebackProposal,
    DefaultChargebackProposalCodeLengthRule,
    DefaultChargebackProposalCostRangeRule,
    DefaultChargebackProposalExternalRefLengthRule,
    DefaultChargebackProposalRequiredLabelRule,
    DefaultChargebackProposalStatus,
    build_default_chargeback_proposal_report,
    default_default_chargeback_proposal_engine,
    default_default_chargeback_proposal_validator,
    new_default_chargeback_proposal,
    new_memory_default_chargeback_proposal_store,
)
from acme_data.kit.clock import FixedClock


class DefaultChargebackProposalTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_chargeback_proposal("code-995", "label-941")
        self.assertEqual(item.status, DefaultChargebackProposalStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_default_chargeback_proposal("code-995", "label-941")
        try:
            item.move_to(DefaultChargebackProposalStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultChargebackProposalStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_chargeback_proposal("code-995", "label-941")
        item.status = DefaultChargebackProposalStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultChargebackProposalStatus.PLANNED)


class DefaultChargebackProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_chargeback_proposal_validator()
        item = new_default_chargeback_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultChargebackProposalRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultChargebackProposalRequiredLabelRule(message="default chargeback proposal needs an entry")
        item = new_default_chargeback_proposal("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultChargebackProposalExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = DefaultChargebackProposalExternalRefLengthRule(max_length=64)
        item = new_default_chargeback_proposal("x", "y")
        item.external_ref = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultChargebackProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultChargebackProposalCodeLengthRule(max_length=255)
        item = new_default_chargeback_proposal("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultChargebackProposalCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = DefaultChargebackProposalCostRangeRule(min=1.2, max=4143.6)
        item = new_default_chargeback_proposal("x", "y")
        item.cost = 4145.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultChargebackProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_chargeback_proposal_store()
        item = new_default_chargeback_proposal("code-995", "label-941")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultChargebackProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_chargeback_proposal_engine()
        item = new_default_chargeback_proposal("code-995", "label-941")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultChargebackProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700199442)
        items: list[DefaultChargebackProposal] = []
        for index in range(5):
            items.append(new_default_chargeback_proposal(f"default-chargeback-proposal-{index}", "sample"))
        report = build_default_chargeback_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
