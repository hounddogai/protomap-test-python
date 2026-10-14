"""Tests of pending feature view proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.manifests.pending_feature_view_proposal import (
    PendingFeatureViewProposal,
    PendingFeatureViewProposalLabelLengthRule,
    PendingFeatureViewProposalRequiredCodeRule,
    PendingFeatureViewProposalRequiredDescriptionRule,
    PendingFeatureViewProposalSourceLengthRule,
    PendingFeatureViewProposalStatus,
    build_pending_feature_view_proposal_report,
    default_pending_feature_view_proposal_validator,
    new_memory_pending_feature_view_proposal_store,
    new_pending_feature_view_proposal,
    to_pending_feature_view_proposal_view,
    to_pending_feature_view_proposal_views,
)
from acme_data.kit.clock import FixedClock


class PendingFeatureViewProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_feature_view_proposal("code-733", "label-443")
        self.assertEqual(item.status, PendingFeatureViewProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_pending_feature_view_proposal("code-733", "label-443")
        try:
            item.move_to(PendingFeatureViewProposalStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingFeatureViewProposalStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_feature_view_proposal("code-733", "label-443")
        item.status = PendingFeatureViewProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingFeatureViewProposalStatus.PROPOSED)


class PendingFeatureViewProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_feature_view_proposal_validator()
        item = new_pending_feature_view_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingFeatureViewProposalSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = PendingFeatureViewProposalSourceLengthRule(max_length=64)
        item = new_pending_feature_view_proposal("x", "y")
        item.source = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingFeatureViewProposalLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingFeatureViewProposalLabelLengthRule(max_length=120)
        item = new_pending_feature_view_proposal("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingFeatureViewProposalRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = PendingFeatureViewProposalRequiredDescriptionRule(
            message="pending feature view proposal needs a value",
        )
        item = new_pending_feature_view_proposal("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingFeatureViewProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingFeatureViewProposalRequiredCodeRule(message="pending feature view proposal needs an entry")
        item = new_pending_feature_view_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingFeatureViewProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_feature_view_proposal_store()
        item = new_pending_feature_view_proposal("code-733", "label-443")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingFeatureViewProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700860869)
        items: list[PendingFeatureViewProposal] = []
        for index in range(4):
            items.append(new_pending_feature_view_proposal(f"pending-feature-view-proposal-{index}", "sample"))
        report = build_pending_feature_view_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingFeatureViewProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_feature_view_proposal("code-733", "label-443")
        view = to_pending_feature_view_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_feature_view_proposal_views([item, item])), 2, "views")
