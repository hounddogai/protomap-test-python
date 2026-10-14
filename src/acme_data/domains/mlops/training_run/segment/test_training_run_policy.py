"""Tests of training run policy."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.segment.training_run_policy import (
    TrainingRunPolicyStatus,
    new_training_run_policy,
)


class TrainingRunPolicyTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_training_run_policy("code-949", "name-128")
        self.assertEqual(item.status, TrainingRunPolicyStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_training_run_policy("code-949", "name-128")
        try:
            item.move_to(TrainingRunPolicyStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunPolicyStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_training_run_policy("code-949", "name-128")
        item.status = TrainingRunPolicyStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunPolicyStatus.PROPOSED)
