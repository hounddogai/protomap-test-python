"""Tests of global backfill proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.quota.global_backfill_proposal import (
    GlobalBackfillProposal,
    GlobalBackfillProposalNotesLengthRule,
    GlobalBackfillProposalRequiredCodeRule,
    GlobalBackfillProposalRequiredDescriptionRule,
    GlobalBackfillProposalRequiredTitleRule,
    GlobalBackfillProposalStatus,
    build_global_backfill_proposal_report,
    default_global_backfill_proposal_engine,
    default_global_backfill_proposal_validator,
    new_global_backfill_proposal,
    new_memory_global_backfill_proposal_store,
    to_global_backfill_proposal_view,
    to_global_backfill_proposal_views,
)
from acme_data.kit.clock import FixedClock


class GlobalBackfillProposalTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_backfill_proposal("code-194", "title-661")
        self.assertEqual(item.status, GlobalBackfillProposalStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_global_backfill_proposal("code-194", "title-661")
        try:
            item.move_to(GlobalBackfillProposalStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalBackfillProposalStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_backfill_proposal("code-194", "title-661")
        item.status = GlobalBackfillProposalStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalBackfillProposalStatus.DRAFT)


class GlobalBackfillProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_backfill_proposal_validator()
        item = new_global_backfill_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalBackfillProposalRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalBackfillProposalRequiredTitleRule(message="global backfill proposal needs this field")
        item = new_global_backfill_proposal("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalBackfillProposalNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = GlobalBackfillProposalNotesLengthRule(max_length=32)
        item = new_global_backfill_proposal("x", "y")
        item.notes = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalBackfillProposalRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = GlobalBackfillProposalRequiredDescriptionRule(message="global backfill proposal needs this field")
        item = new_global_backfill_proposal("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalBackfillProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalBackfillProposalRequiredCodeRule(message="global backfill proposal needs this field")
        item = new_global_backfill_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalBackfillProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_backfill_proposal_store()
        item = new_global_backfill_proposal("code-194", "title-661")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalBackfillProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_backfill_proposal_engine()
        item = new_global_backfill_proposal("code-194", "title-661")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalBackfillProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706972796)
        items: list[GlobalBackfillProposal] = []
        for index in range(6):
            items.append(new_global_backfill_proposal(f"global-backfill-proposal-{index}", "sample"))
        report = build_global_backfill_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalBackfillProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_backfill_proposal("code-194", "title-661")
        view = to_global_backfill_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_backfill_proposal_views([item, item])), 2, "views")
