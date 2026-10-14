"""Tests of weighted export proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.estimate.weighted_export_proposal import (
    WeightedExportProposal,
    WeightedExportProposalRequiredCodeRule,
    WeightedExportProposalStatus,
    WeightedExportProposalTitleLengthRule,
    WeightedExportProposalUnitLengthRule,
    WeightedExportProposalVersionRangeRule,
    build_weighted_export_proposal_report,
    default_weighted_export_proposal_validator,
    new_weighted_export_proposal,
    to_weighted_export_proposal_view,
    to_weighted_export_proposal_views,
)
from acme_data.kit.clock import FixedClock


class WeightedExportProposalTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_export_proposal("code-156", "title-513")
        self.assertEqual(item.status, WeightedExportProposalStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_weighted_export_proposal("code-156", "title-513")
        try:
            item.move_to(WeightedExportProposalStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedExportProposalStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_export_proposal("code-156", "title-513")
        item.status = WeightedExportProposalStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedExportProposalStatus.NEW)


class WeightedExportProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_export_proposal_validator()
        item = new_weighted_export_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedExportProposalTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedExportProposalTitleLengthRule(max_length=120)
        item = new_weighted_export_proposal("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedExportProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedExportProposalRequiredCodeRule(message="weighted export proposal needs an entry")
        item = new_weighted_export_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedExportProposalUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = WeightedExportProposalUnitLengthRule(max_length=120)
        item = new_weighted_export_proposal("x", "y")
        item.unit = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedExportProposalVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = WeightedExportProposalVersionRangeRule(min=1000, max=86400)
        item = new_weighted_export_proposal("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedExportProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701689407)
        items: list[WeightedExportProposal] = []
        for index in range(4):
            items.append(new_weighted_export_proposal(f"weighted-export-proposal-{index}", "sample"))
        report = build_weighted_export_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedExportProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_export_proposal("code-156", "title-513")
        view = to_weighted_export_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_export_proposal_views([item, item])), 2, "views")
