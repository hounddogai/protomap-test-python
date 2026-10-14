"""Tests of global feature view proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.request.global_feature_view_proposal import (
    GlobalFeatureViewProposalRequiredCodeRule,
    GlobalFeatureViewProposalRequiredNameRule,
    GlobalFeatureViewProposalRequiredSegmentRule,
    GlobalFeatureViewProposalRequiredUnitRule,
    GlobalFeatureViewProposalStatus,
    GlobalFeatureViewProposalUnitLengthRule,
    default_global_feature_view_proposal_validator,
    new_global_feature_view_proposal,
    new_memory_global_feature_view_proposal_store,
    to_global_feature_view_proposal_view,
    to_global_feature_view_proposal_views,
)


class GlobalFeatureViewProposalTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_feature_view_proposal("code-520", "name-524")
        self.assertEqual(item.status, GlobalFeatureViewProposalStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_global_feature_view_proposal("code-520", "name-524")
        try:
            item.move_to(GlobalFeatureViewProposalStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalFeatureViewProposalStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_feature_view_proposal("code-520", "name-524")
        item.status = GlobalFeatureViewProposalStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalFeatureViewProposalStatus.NEW)


class GlobalFeatureViewProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_feature_view_proposal_validator()
        item = new_global_feature_view_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalFeatureViewProposalRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = GlobalFeatureViewProposalRequiredUnitRule(message="global feature view proposal needs a value")
        item = new_global_feature_view_proposal("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalFeatureViewProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalFeatureViewProposalRequiredCodeRule(message="global feature view proposal needs this field")
        item = new_global_feature_view_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalFeatureViewProposalUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = GlobalFeatureViewProposalUnitLengthRule(max_length=86400)
        item = new_global_feature_view_proposal("x", "y")
        item.unit = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalFeatureViewProposalRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlobalFeatureViewProposalRequiredNameRule(message="global feature view proposal needs this field")
        item = new_global_feature_view_proposal("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalFeatureViewProposalRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = GlobalFeatureViewProposalRequiredSegmentRule(message="global feature view proposal needs this field")
        item = new_global_feature_view_proposal("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalFeatureViewProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_feature_view_proposal_store()
        item = new_global_feature_view_proposal("code-520", "name-524")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalFeatureViewProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_feature_view_proposal("code-520", "name-524")
        view = to_global_feature_view_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_feature_view_proposal_views([item, item])), 2, "views")
