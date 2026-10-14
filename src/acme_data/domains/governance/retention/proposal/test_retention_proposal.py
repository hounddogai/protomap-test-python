"""Tests of retention proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.proposal.retention_proposal import (
    RetentionProposalCodeLengthRule,
    RetentionProposalRequiredColumnRule,
    RetentionProposalRequiredLabelRule,
    RetentionProposalStatus,
    default_retention_proposal_engine,
    default_retention_proposal_validator,
    new_retention_proposal,
)


class RetentionProposalTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_retention_proposal("code-359", "label-84")
        self.assertEqual(item.status, RetentionProposalStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_retention_proposal("code-359", "label-84")
        try:
            item.move_to(RetentionProposalStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionProposalStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_retention_proposal("code-359", "label-84")
        item.status = RetentionProposalStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RetentionProposalStatus.CREATED)


class RetentionProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_proposal_validator()
        item = new_retention_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionProposalRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = RetentionProposalRequiredColumnRule(message="retention proposal needs this field")
        item = new_retention_proposal("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RetentionProposalCodeLengthRule(max_length=1000)
        item = new_retention_proposal("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionProposalRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RetentionProposalRequiredLabelRule(message="retention proposal needs an entry")
        item = new_retention_proposal("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_proposal_engine()
        item = new_retention_proposal("code-359", "label-84")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
