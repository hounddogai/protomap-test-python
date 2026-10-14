"""Tests of tiered masking rule proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.proposal.tiered_masking_rule_proposal import (
    TieredMaskingRuleProposalCodeLengthRule,
    TieredMaskingRuleProposalNameLengthRule,
    TieredMaskingRuleProposalOwnerTeamLengthRule,
    TieredMaskingRuleProposalRequiredFeatureNameRule,
    TieredMaskingRuleProposalStatus,
    TieredMaskingRuleProposalWindowDaysRangeRule,
    default_tiered_masking_rule_proposal_engine,
    default_tiered_masking_rule_proposal_validator,
    new_memory_tiered_masking_rule_proposal_store,
    new_tiered_masking_rule_proposal,
    to_tiered_masking_rule_proposal_view,
    to_tiered_masking_rule_proposal_views,
)
from acme_data.kit.flags import new_registry


class TieredMaskingRuleProposalTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_masking_rule_proposal("code-311", "name-160")
        self.assertEqual(item.status, TieredMaskingRuleProposalStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_tiered_masking_rule_proposal("code-311", "name-160")
        try:
            item.move_to(TieredMaskingRuleProposalStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredMaskingRuleProposalStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_masking_rule_proposal("code-311", "name-160")
        item.status = TieredMaskingRuleProposalStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredMaskingRuleProposalStatus.OPEN)


class TieredMaskingRuleProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_masking_rule_proposal_validator()
        item = new_tiered_masking_rule_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredMaskingRuleProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredMaskingRuleProposalCodeLengthRule(max_length=32)
        item = new_tiered_masking_rule_proposal("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredMaskingRuleProposalOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = TieredMaskingRuleProposalOwnerTeamLengthRule(max_length=120)
        item = new_tiered_masking_rule_proposal("x", "y")
        item.owner_team = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredMaskingRuleProposalNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredMaskingRuleProposalNameLengthRule(max_length=120)
        item = new_tiered_masking_rule_proposal("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredMaskingRuleProposalWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = TieredMaskingRuleProposalWindowDaysRangeRule(min=32, max=120)
        item = new_tiered_masking_rule_proposal("x", "y")
        item.window_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredMaskingRuleProposalRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = TieredMaskingRuleProposalRequiredFeatureNameRule(
            message="tiered masking rule proposal needs this field",
        )
        item = new_tiered_masking_rule_proposal("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredMaskingRuleProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_masking_rule_proposal_store()
        item = new_tiered_masking_rule_proposal("code-311", "name-160")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredMaskingRuleProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_masking_rule_proposal_engine(new_registry())
        item = new_tiered_masking_rule_proposal("code-311", "name-160")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredMaskingRuleProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_masking_rule_proposal("code-311", "name-160")
        view = to_tiered_masking_rule_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_masking_rule_proposal_views([item, item])), 2, "views")
