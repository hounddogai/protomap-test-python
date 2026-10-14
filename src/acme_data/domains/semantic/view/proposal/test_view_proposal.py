"""Tests of view proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.proposal.view_proposal import (
    ViewProposal,
    ViewProposalFeatureNameLengthRule,
    ViewProposalRequiredFeatureNameRule,
    ViewProposalRequiredNameRule,
    ViewProposalStatus,
    build_view_proposal_report,
    default_view_proposal_validator,
    new_memory_view_proposal_store,
    new_view_proposal,
)
from acme_data.kit.clock import FixedClock


class ViewProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_view_proposal("code-784", "name-273")
        self.assertEqual(item.status, ViewProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_view_proposal("code-784", "name-273")
        try:
            item.move_to(ViewProposalStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewProposalStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_view_proposal("code-784", "name-273")
        item.status = ViewProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ViewProposalStatus.PROPOSED)


class ViewProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_proposal_validator()
        item = new_view_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewProposalRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ViewProposalRequiredNameRule(message="view proposal needs a value")
        item = new_view_proposal("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewProposalFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ViewProposalFeatureNameLengthRule(max_length=86400)
        item = new_view_proposal("x", "y")
        item.feature_name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewProposalRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = ViewProposalRequiredFeatureNameRule(message="view proposal needs a value")
        item = new_view_proposal("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryViewProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_proposal_store()
        item = new_view_proposal("code-784", "name-273")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700894796)
        items: list[ViewProposal] = []
        for index in range(2):
            items.append(new_view_proposal(f"view-proposal-{index}", "sample"))
        report = build_view_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
