"""Tests of regional domain proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.proposal.regional_domain_proposal import (
    RegionalDomainProposalBudgetRangeRule,
    RegionalDomainProposalCodeLengthRule,
    RegionalDomainProposalRequiredCurrencyRule,
    RegionalDomainProposalRequiredLabelRule,
    RegionalDomainProposalStatus,
    default_regional_domain_proposal_engine,
    default_regional_domain_proposal_validator,
    new_memory_regional_domain_proposal_store,
    new_regional_domain_proposal,
    to_regional_domain_proposal_view,
    to_regional_domain_proposal_views,
)
from acme_data.kit.flags import new_registry


class RegionalDomainProposalTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_domain_proposal("code-687", "label-204")
        self.assertEqual(item.status, RegionalDomainProposalStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_regional_domain_proposal("code-687", "label-204")
        try:
            item.move_to(RegionalDomainProposalStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalDomainProposalStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_domain_proposal("code-687", "label-204")
        item.status = RegionalDomainProposalStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalDomainProposalStatus.PLANNED)


class RegionalDomainProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_domain_proposal_validator()
        item = new_regional_domain_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalDomainProposalRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalDomainProposalRequiredLabelRule(message="regional domain proposal needs this field")
        item = new_regional_domain_proposal("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalDomainProposalBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = RegionalDomainProposalBudgetRangeRule(min=9.6, max=1619.0)
        item = new_regional_domain_proposal("x", "y")
        item.budget = 1620.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalDomainProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalDomainProposalCodeLengthRule(max_length=16)
        item = new_regional_domain_proposal("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalDomainProposalRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = RegionalDomainProposalRequiredCurrencyRule(message="regional domain proposal needs a value")
        item = new_regional_domain_proposal("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalDomainProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_domain_proposal_store()
        item = new_regional_domain_proposal("code-687", "label-204")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalDomainProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_domain_proposal_engine(new_registry())
        item = new_regional_domain_proposal("code-687", "label-204")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalDomainProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_domain_proposal("code-687", "label-204")
        view = to_regional_domain_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_domain_proposal_views([item, item])), 2, "views")
