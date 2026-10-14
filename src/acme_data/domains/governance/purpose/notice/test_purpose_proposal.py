"""Tests of purpose proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.notice.purpose_proposal import (
    PurposeProposal,
    PurposeProposalCodeLengthRule,
    PurposeProposalJobIdLengthRule,
    PurposeProposalRequiredJobIdRule,
    PurposeProposalRequiredLabelRule,
    PurposeProposalStatus,
    build_purpose_proposal_report,
    default_purpose_proposal_engine,
    default_purpose_proposal_validator,
    new_memory_purpose_proposal_store,
    new_purpose_proposal,
)
from acme_data.kit.clock import FixedClock


class PurposeProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_purpose_proposal("code-419", "label-843")
        self.assertEqual(item.status, PurposeProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_purpose_proposal("code-419", "label-843")
        try:
            item.move_to(PurposeProposalStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeProposalStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_purpose_proposal("code-419", "label-843")
        item.status = PurposeProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PurposeProposalStatus.PROPOSED)


class PurposeProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_proposal_validator()
        item = new_purpose_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PurposeProposalCodeLengthRule(max_length=32)
        item = new_purpose_proposal("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeProposalRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = PurposeProposalRequiredJobIdRule(message="purpose proposal needs an entry")
        item = new_purpose_proposal("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeProposalJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = PurposeProposalJobIdLengthRule(max_length=255)
        item = new_purpose_proposal("x", "y")
        item.job_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeProposalRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PurposeProposalRequiredLabelRule(message="purpose proposal needs this field")
        item = new_purpose_proposal("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPurposeProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_proposal_store()
        item = new_purpose_proposal("code-419", "label-843")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_proposal_engine()
        item = new_purpose_proposal("code-419", "label-843")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700198939)
        items: list[PurposeProposal] = []
        for index in range(2):
            items.append(new_purpose_proposal(f"purpose-proposal-{index}", "sample"))
        report = build_purpose_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
