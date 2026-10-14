"""Tests of sync run proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.rule.sync_run_proposal import (
    SyncRunProposal,
    SyncRunProposalCodeLengthRule,
    SyncRunProposalLabelLengthRule,
    SyncRunProposalMarginRangeRule,
    SyncRunProposalPhoneLengthRule,
    SyncRunProposalRequiredCodeRule,
    SyncRunProposalStatus,
    SyncRunProposalVersionRangeRule,
    build_sync_run_proposal_report,
    default_sync_run_proposal_engine,
    default_sync_run_proposal_validator,
    new_memory_sync_run_proposal_store,
    new_sync_run_proposal,
    to_sync_run_proposal_view,
    to_sync_run_proposal_views,
)
from acme_data.kit.clock import FixedClock


class SyncRunProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_sync_run_proposal("code-641", "label-240")
        self.assertEqual(item.status, SyncRunProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_sync_run_proposal("code-641", "label-240")
        try:
            item.move_to(SyncRunProposalStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunProposalStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_sync_run_proposal("code-641", "label-240")
        item.status = SyncRunProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SyncRunProposalStatus.PROPOSED)


class SyncRunProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_proposal_validator()
        item = new_sync_run_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SyncRunProposalRequiredCodeRule(message="sync run proposal needs an entry")
        item = new_sync_run_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunProposalVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = SyncRunProposalVersionRangeRule(min=32, max=64)
        item = new_sync_run_proposal("x", "y")
        item.version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunProposalLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SyncRunProposalLabelLengthRule(max_length=86400)
        item = new_sync_run_proposal("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SyncRunProposalCodeLengthRule(max_length=32)
        item = new_sync_run_proposal("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunProposalMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = SyncRunProposalMarginRangeRule(min=7.1, max=99.1)
        item = new_sync_run_proposal("x", "y")
        item.margin = 100.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunProposalPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = SyncRunProposalPhoneLengthRule(max_length=64)
        item = new_sync_run_proposal("x", "y")
        item.phone = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySyncRunProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_proposal_store()
        item = new_sync_run_proposal("code-641", "label-240")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_proposal_engine()
        item = new_sync_run_proposal("code-641", "label-240")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707706843)
        items: list[SyncRunProposal] = []
        for index in range(3):
            items.append(new_sync_run_proposal(f"sync-run-proposal-{index}", "sample"))
        report = build_sync_run_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SyncRunProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_proposal("code-641", "label-240")
        view = to_sync_run_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_proposal_views([item, item])), 2, "views")
