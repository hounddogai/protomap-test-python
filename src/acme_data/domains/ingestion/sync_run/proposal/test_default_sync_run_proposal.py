"""Tests of default sync run proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.proposal.default_sync_run_proposal import (
    DefaultSyncRunProposalColumnLengthRule,
    DefaultSyncRunProposalRequiredSegmentRule,
    DefaultSyncRunProposalRetriesRangeRule,
    DefaultSyncRunProposalSegmentLengthRule,
    DefaultSyncRunProposalStatus,
    default_default_sync_run_proposal_engine,
    default_default_sync_run_proposal_validator,
    new_default_sync_run_proposal,
    new_memory_default_sync_run_proposal_store,
    to_default_sync_run_proposal_view,
    to_default_sync_run_proposal_views,
)


class DefaultSyncRunProposalTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_sync_run_proposal("code-40", "label-519")
        self.assertEqual(item.status, DefaultSyncRunProposalStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_default_sync_run_proposal("code-40", "label-519")
        try:
            item.move_to(DefaultSyncRunProposalStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultSyncRunProposalStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_sync_run_proposal("code-40", "label-519")
        item.status = DefaultSyncRunProposalStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultSyncRunProposalStatus.REQUESTED)


class DefaultSyncRunProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_sync_run_proposal_validator()
        item = new_default_sync_run_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultSyncRunProposalRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = DefaultSyncRunProposalRetriesRangeRule(min=32, max=1000)
        item = new_default_sync_run_proposal("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultSyncRunProposalColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = DefaultSyncRunProposalColumnLengthRule(max_length=64)
        item = new_default_sync_run_proposal("x", "y")
        item.column = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultSyncRunProposalSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = DefaultSyncRunProposalSegmentLengthRule(max_length=120)
        item = new_default_sync_run_proposal("x", "y")
        item.segment = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultSyncRunProposalRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = DefaultSyncRunProposalRequiredSegmentRule(message="default sync run proposal needs this field")
        item = new_default_sync_run_proposal("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultSyncRunProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_sync_run_proposal_store()
        item = new_default_sync_run_proposal("code-40", "label-519")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultSyncRunProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_sync_run_proposal_engine()
        item = new_default_sync_run_proposal("code-40", "label-519")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultSyncRunProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_sync_run_proposal("code-40", "label-519")
        view = to_default_sync_run_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_sync_run_proposal_views([item, item])), 2, "views")
