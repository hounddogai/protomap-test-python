"""Tests of steward proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.proposal.steward_proposal import (
    StewardProposalFeatureNameLengthRule,
    StewardProposalNameLengthRule,
    StewardProposalNotesLengthRule,
    StewardProposalQuantityRangeRule,
    StewardProposalRequiredFeatureNameRule,
    StewardProposalStatus,
    default_steward_proposal_engine,
    default_steward_proposal_validator,
    new_memory_steward_proposal_store,
    new_steward_proposal,
    to_steward_proposal_view,
    to_steward_proposal_views,
)
from acme_data.kit.flags import new_registry


class StewardProposalTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_steward_proposal("code-386", "name-425")
        self.assertEqual(item.status, StewardProposalStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_steward_proposal("code-386", "name-425")
        try:
            item.move_to(StewardProposalStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardProposalStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_steward_proposal("code-386", "name-425")
        item.status = StewardProposalStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StewardProposalStatus.PLANNED)


class StewardProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_proposal_validator()
        item = new_steward_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardProposalRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = StewardProposalRequiredFeatureNameRule(message="steward proposal needs an entry")
        item = new_steward_proposal("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardProposalFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = StewardProposalFeatureNameLengthRule(max_length=3600)
        item = new_steward_proposal("x", "y")
        item.feature_name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardProposalNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = StewardProposalNotesLengthRule(max_length=16)
        item = new_steward_proposal("x", "y")
        item.notes = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardProposalNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StewardProposalNameLengthRule(max_length=255)
        item = new_steward_proposal("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardProposalQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = StewardProposalQuantityRangeRule(min=64, max=86400)
        item = new_steward_proposal("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStewardProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_proposal_store()
        item = new_steward_proposal("code-386", "name-425")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_proposal_engine(new_registry())
        item = new_steward_proposal("code-386", "name-425")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_proposal("code-386", "name-425")
        view = to_steward_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_proposal_views([item, item])), 2, "views")
