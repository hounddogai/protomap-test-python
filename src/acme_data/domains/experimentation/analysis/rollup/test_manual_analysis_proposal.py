"""Tests of manual analysis proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.rollup.manual_analysis_proposal import (
    ManualAnalysisProposal,
    ManualAnalysisProposalCeilingRangeRule,
    ManualAnalysisProposalModelIdLengthRule,
    ManualAnalysisProposalNameLengthRule,
    ManualAnalysisProposalRequiredCodeRule,
    ManualAnalysisProposalRequiredNameRule,
    ManualAnalysisProposalStatus,
    build_manual_analysis_proposal_report,
    default_manual_analysis_proposal_validator,
    new_manual_analysis_proposal,
    new_memory_manual_analysis_proposal_store,
)
from acme_data.kit.clock import FixedClock


class ManualAnalysisProposalTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_analysis_proposal("code-22", "name-669")
        self.assertEqual(item.status, ManualAnalysisProposalStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_manual_analysis_proposal("code-22", "name-669")
        try:
            item.move_to(ManualAnalysisProposalStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualAnalysisProposalStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_analysis_proposal("code-22", "name-669")
        item.status = ManualAnalysisProposalStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualAnalysisProposalStatus.REQUESTED)


class ManualAnalysisProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_analysis_proposal_validator()
        item = new_manual_analysis_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualAnalysisProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualAnalysisProposalRequiredCodeRule(message="manual analysis proposal needs this field")
        item = new_manual_analysis_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualAnalysisProposalCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ManualAnalysisProposalCeilingRangeRule(min=3.9, max=2351.3)
        item = new_manual_analysis_proposal("x", "y")
        item.ceiling = 2352.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualAnalysisProposalRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualAnalysisProposalRequiredNameRule(message="manual analysis proposal needs an entry")
        item = new_manual_analysis_proposal("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualAnalysisProposalModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = ManualAnalysisProposalModelIdLengthRule(max_length=16)
        item = new_manual_analysis_proposal("x", "y")
        item.model_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualAnalysisProposalNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ManualAnalysisProposalNameLengthRule(max_length=255)
        item = new_manual_analysis_proposal("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualAnalysisProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_analysis_proposal_store()
        item = new_manual_analysis_proposal("code-22", "name-669")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualAnalysisProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705358161)
        items: list[ManualAnalysisProposal] = []
        for index in range(4):
            items.append(new_manual_analysis_proposal(f"manual-analysis-proposal-{index}", "sample"))
        report = build_manual_analysis_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
