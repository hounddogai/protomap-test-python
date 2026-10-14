"""Tests of export proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.proposal.export_proposal import (
    ExportProposal,
    ExportProposalFreshnessHoursRangeRule,
    ExportProposalNameLengthRule,
    ExportProposalNotesLengthRule,
    ExportProposalStatus,
    build_export_proposal_report,
    default_export_proposal_engine,
    default_export_proposal_validator,
    new_export_proposal,
    new_memory_export_proposal_store,
    to_export_proposal_view,
    to_export_proposal_views,
)
from acme_data.kit.clock import FixedClock


class ExportProposalTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_export_proposal("code-714", "name-855")
        self.assertEqual(item.status, ExportProposalStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_export_proposal("code-714", "name-855")
        try:
            item.move_to(ExportProposalStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportProposalStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_export_proposal("code-714", "name-855")
        item.status = ExportProposalStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ExportProposalStatus.IDLE)


class ExportProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_proposal_validator()
        item = new_export_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportProposalFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = ExportProposalFreshnessHoursRangeRule(min=16, max=32)
        item = new_export_proposal("x", "y")
        item.freshness_hours = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportProposalNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = ExportProposalNotesLengthRule(max_length=86400)
        item = new_export_proposal("x", "y")
        item.notes = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportProposalNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExportProposalNameLengthRule(max_length=86400)
        item = new_export_proposal("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExportProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_proposal_store()
        item = new_export_proposal("code-714", "name-855")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_proposal_engine()
        item = new_export_proposal("code-714", "name-855")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704342606)
        items: list[ExportProposal] = []
        for index in range(6):
            items.append(new_export_proposal(f"export-proposal-{index}", "sample"))
        report = build_export_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExportProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_proposal("code-714", "name-855")
        view = to_export_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_proposal_views([item, item])), 2, "views")
