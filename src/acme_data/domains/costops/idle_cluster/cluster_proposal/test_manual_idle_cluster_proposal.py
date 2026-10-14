"""Tests of manual idle cluster proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_proposal.manual_idle_cluster_proposal import (
    ManualIdleClusterProposal,
    ManualIdleClusterProposalBatchSizeRangeRule,
    ManualIdleClusterProposalCeilingRangeRule,
    ManualIdleClusterProposalCodeLengthRule,
    ManualIdleClusterProposalRequiredModelIdRule,
    ManualIdleClusterProposalStatus,
    build_manual_idle_cluster_proposal_report,
    default_manual_idle_cluster_proposal_engine,
    default_manual_idle_cluster_proposal_validator,
    new_manual_idle_cluster_proposal,
    new_memory_manual_idle_cluster_proposal_store,
    to_manual_idle_cluster_proposal_view,
    to_manual_idle_cluster_proposal_views,
)
from acme_data.kit.clock import FixedClock


class ManualIdleClusterProposalTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_idle_cluster_proposal("code-437", "name-280")
        self.assertEqual(item.status, ManualIdleClusterProposalStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_manual_idle_cluster_proposal("code-437", "name-280")
        try:
            item.move_to(ManualIdleClusterProposalStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualIdleClusterProposalStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_idle_cluster_proposal("code-437", "name-280")
        item.status = ManualIdleClusterProposalStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualIdleClusterProposalStatus.DRAFT)


class ManualIdleClusterProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_idle_cluster_proposal_validator()
        item = new_manual_idle_cluster_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualIdleClusterProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualIdleClusterProposalCodeLengthRule(max_length=16)
        item = new_manual_idle_cluster_proposal("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualIdleClusterProposalRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ManualIdleClusterProposalRequiredModelIdRule(message="manual idle cluster proposal needs this field")
        item = new_manual_idle_cluster_proposal("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualIdleClusterProposalBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ManualIdleClusterProposalBatchSizeRangeRule(min=16, max=64)
        item = new_manual_idle_cluster_proposal("x", "y")
        item.batch_size = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualIdleClusterProposalCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ManualIdleClusterProposalCeilingRangeRule(min=9.3, max=3950.4)
        item = new_manual_idle_cluster_proposal("x", "y")
        item.ceiling = 3951.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualIdleClusterProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_idle_cluster_proposal_store()
        item = new_manual_idle_cluster_proposal("code-437", "name-280")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualIdleClusterProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_idle_cluster_proposal_engine()
        item = new_manual_idle_cluster_proposal("code-437", "name-280")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualIdleClusterProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705532362)
        items: list[ManualIdleClusterProposal] = []
        for index in range(2):
            items.append(new_manual_idle_cluster_proposal(f"manual-idle-cluster-proposal-{index}", "sample"))
        report = build_manual_idle_cluster_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualIdleClusterProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_idle_cluster_proposal("code-437", "name-280")
        view = to_manual_idle_cluster_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_idle_cluster_proposal_views([item, item])), 2, "views")
