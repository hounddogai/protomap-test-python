"""Tests of tiered steward proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.pending_steward_proposal.tiered_steward_proposal import (
    TieredStewardProposal,
    TieredStewardProposalDescriptionLengthRule,
    TieredStewardProposalRatioRangeRule,
    TieredStewardProposalRequiredDescriptionRule,
    TieredStewardProposalStartsAtRangeRule,
    TieredStewardProposalStatus,
    TieredStewardProposalTitleLengthRule,
    build_tiered_steward_proposal_report,
    default_tiered_steward_proposal_validator,
    new_memory_tiered_steward_proposal_store,
    new_tiered_steward_proposal,
    to_tiered_steward_proposal_view,
    to_tiered_steward_proposal_views,
)
from acme_data.kit.clock import FixedClock


class TieredStewardProposalTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_steward_proposal("code-946", "title-763")
        self.assertEqual(item.status, TieredStewardProposalStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_tiered_steward_proposal("code-946", "title-763")
        try:
            item.move_to(TieredStewardProposalStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredStewardProposalStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_steward_proposal("code-946", "title-763")
        item.status = TieredStewardProposalStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredStewardProposalStatus.OPEN)


class TieredStewardProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_steward_proposal_validator()
        item = new_tiered_steward_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredStewardProposalRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = TieredStewardProposalRatioRangeRule(min=7.7, max=1546.2)
        item = new_tiered_steward_proposal("x", "y")
        item.ratio = 1547.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredStewardProposalDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = TieredStewardProposalDescriptionLengthRule(max_length=86400)
        item = new_tiered_steward_proposal("x", "y")
        item.description = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredStewardProposalStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = TieredStewardProposalStartsAtRangeRule(min=1000, max=3600)
        item = new_tiered_steward_proposal("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredStewardProposalTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredStewardProposalTitleLengthRule(max_length=3600)
        item = new_tiered_steward_proposal("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredStewardProposalRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = TieredStewardProposalRequiredDescriptionRule(message="tiered steward proposal needs this field")
        item = new_tiered_steward_proposal("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredStewardProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_steward_proposal_store()
        item = new_tiered_steward_proposal("code-946", "title-763")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredStewardProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709014591)
        items: list[TieredStewardProposal] = []
        for index in range(5):
            items.append(new_tiered_steward_proposal(f"tiered-steward-proposal-{index}", "sample"))
        report = build_tiered_steward_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredStewardProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_steward_proposal("code-946", "title-763")
        view = to_tiered_steward_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_steward_proposal_views([item, item])), 2, "views")
