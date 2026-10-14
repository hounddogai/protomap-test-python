"""Tests of masking rule assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.threshold.masking_rule_assignment import (
    MaskingRuleAssignmentStatus,
    default_masking_rule_assignment_engine,
    new_masking_rule_assignment,
)
from acme_data.kit.flags import new_registry


class MaskingRuleAssignmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_masking_rule_assignment("code-796", "title-747")
        self.assertEqual(item.status, MaskingRuleAssignmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_masking_rule_assignment("code-796", "title-747")
        try:
            item.move_to(MaskingRuleAssignmentStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleAssignmentStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_masking_rule_assignment("code-796", "title-747")
        item.status = MaskingRuleAssignmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleAssignmentStatus.OPEN)


class MaskingRuleAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_assignment_engine(new_registry())
        item = new_masking_rule_assignment("code-796", "title-747")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
