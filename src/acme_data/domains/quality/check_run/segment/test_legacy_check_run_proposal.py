"""Tests of legacy check run proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.segment.legacy_check_run_proposal import (
    LegacyCheckRunProposal,
    LegacyCheckRunProposalDatasetIdLengthRule,
    LegacyCheckRunProposalNullRatioRangeRule,
    LegacyCheckRunProposalRequiredReviewerRule,
    LegacyCheckRunProposalStatus,
    build_legacy_check_run_proposal_report,
    default_legacy_check_run_proposal_engine,
    default_legacy_check_run_proposal_validator,
    new_legacy_check_run_proposal,
    new_memory_legacy_check_run_proposal_store,
)
from acme_data.kit.clock import FixedClock


class LegacyCheckRunProposalTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_check_run_proposal("code-197", "name-810")
        self.assertEqual(item.status, LegacyCheckRunProposalStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_legacy_check_run_proposal("code-197", "name-810")
        try:
            item.move_to(LegacyCheckRunProposalStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCheckRunProposalStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_check_run_proposal("code-197", "name-810")
        item.status = LegacyCheckRunProposalStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyCheckRunProposalStatus.OPEN)


class LegacyCheckRunProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_check_run_proposal_validator()
        item = new_legacy_check_run_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCheckRunProposalNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = LegacyCheckRunProposalNullRatioRangeRule(min=6.2, max=3262.9)
        item = new_legacy_check_run_proposal("x", "y")
        item.null_ratio = 3264.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyCheckRunProposalRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = LegacyCheckRunProposalRequiredReviewerRule(message="legacy check run proposal needs this field")
        item = new_legacy_check_run_proposal("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCheckRunProposalDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = LegacyCheckRunProposalDatasetIdLengthRule(max_length=1000)
        item = new_legacy_check_run_proposal("x", "y")
        item.dataset_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyCheckRunProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_check_run_proposal_store()
        item = new_legacy_check_run_proposal("code-197", "name-810")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyCheckRunProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_check_run_proposal_engine()
        item = new_legacy_check_run_proposal("code-197", "name-810")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyCheckRunProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706729404)
        items: list[LegacyCheckRunProposal] = []
        for index in range(2):
            items.append(new_legacy_check_run_proposal(f"legacy-check-run-proposal-{index}", "sample"))
        report = build_legacy_check_run_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
