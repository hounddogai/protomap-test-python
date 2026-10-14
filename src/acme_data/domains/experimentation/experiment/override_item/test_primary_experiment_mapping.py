"""Tests of primary experiment mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.override_item.primary_experiment_mapping import (
    PrimaryExperimentMappingStatus,
    new_primary_experiment_mapping,
)


class PrimaryExperimentMappingTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_experiment_mapping("code-106", "name-313")
        self.assertEqual(item.status, PrimaryExperimentMappingStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_primary_experiment_mapping("code-106", "name-313")
        try:
            item.move_to(PrimaryExperimentMappingStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryExperimentMappingStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_experiment_mapping("code-106", "name-313")
        item.status = PrimaryExperimentMappingStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryExperimentMappingStatus.DRAFT)
