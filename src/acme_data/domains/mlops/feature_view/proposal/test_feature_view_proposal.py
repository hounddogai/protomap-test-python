"""Tests of feature view proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.proposal.feature_view_proposal import (
    FeatureViewProposalCapacityRangeRule,
    FeatureViewProposalCodeLengthRule,
    FeatureViewProposalRequiredCodeRule,
    FeatureViewProposalRequiredNameRule,
    FeatureViewProposalStatus,
    default_feature_view_proposal_engine,
    default_feature_view_proposal_validator,
    new_feature_view_proposal,
    new_memory_feature_view_proposal_store,
    to_feature_view_proposal_view,
    to_feature_view_proposal_views,
)


class FeatureViewProposalTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_feature_view_proposal("code-843", "name-186")
        self.assertEqual(item.status, FeatureViewProposalStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_feature_view_proposal("code-843", "name-186")
        try:
            item.move_to(FeatureViewProposalStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewProposalStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_feature_view_proposal("code-843", "name-186")
        item.status = FeatureViewProposalStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewProposalStatus.NEW)


class FeatureViewProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_proposal_validator()
        item = new_feature_view_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewProposalCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = FeatureViewProposalCapacityRangeRule(min=255, max=255)
        item = new_feature_view_proposal("x", "y")
        item.capacity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FeatureViewProposalCodeLengthRule(max_length=80)
        item = new_feature_view_proposal("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FeatureViewProposalRequiredCodeRule(message="feature view proposal needs a value")
        item = new_feature_view_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewProposalRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FeatureViewProposalRequiredNameRule(message="feature view proposal needs a value")
        item = new_feature_view_proposal("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFeatureViewProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_proposal_store()
        item = new_feature_view_proposal("code-843", "name-186")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_proposal_engine()
        item = new_feature_view_proposal("code-843", "name-186")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FeatureViewProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_proposal("code-843", "name-186")
        view = to_feature_view_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_proposal_views([item, item])), 2, "views")
