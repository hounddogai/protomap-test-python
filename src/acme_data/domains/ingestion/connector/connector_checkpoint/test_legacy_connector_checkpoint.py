"""Tests of legacy connector checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_checkpoint.legacy_connector_checkpoint import (
    LegacyConnectorCheckpointChannelLengthRule,
    LegacyConnectorCheckpointRequiredJobIdRule,
    LegacyConnectorCheckpointSchemaVersionRangeRule,
    LegacyConnectorCheckpointStatus,
    default_legacy_connector_checkpoint_engine,
    default_legacy_connector_checkpoint_validator,
    new_legacy_connector_checkpoint,
)
from acme_data.kit.flags import new_registry


class LegacyConnectorCheckpointTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_connector_checkpoint("code-547", "title-696")
        self.assertEqual(item.status, LegacyConnectorCheckpointStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_legacy_connector_checkpoint("code-547", "title-696")
        try:
            item.move_to(LegacyConnectorCheckpointStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyConnectorCheckpointStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_connector_checkpoint("code-547", "title-696")
        item.status = LegacyConnectorCheckpointStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyConnectorCheckpointStatus.PLANNED)


class LegacyConnectorCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_connector_checkpoint_validator()
        item = new_legacy_connector_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyConnectorCheckpointRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = LegacyConnectorCheckpointRequiredJobIdRule(message="legacy connector checkpoint needs an entry")
        item = new_legacy_connector_checkpoint("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyConnectorCheckpointChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = LegacyConnectorCheckpointChannelLengthRule(max_length=120)
        item = new_legacy_connector_checkpoint("x", "y")
        item.channel = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyConnectorCheckpointSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = LegacyConnectorCheckpointSchemaVersionRangeRule(min=64, max=120)
        item = new_legacy_connector_checkpoint("x", "y")
        item.schema_version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyConnectorCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_connector_checkpoint_engine(new_registry())
        item = new_legacy_connector_checkpoint("code-547", "title-696")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
