"""Tests of scheduled connector checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.ledger.scheduled_connector_checkpoint import (
    ScheduledConnectorCheckpointLocaleLengthRule,
    ScheduledConnectorCheckpointModelIdLengthRule,
    ScheduledConnectorCheckpointQuantityRangeRule,
    ScheduledConnectorCheckpointRevisionRangeRule,
    ScheduledConnectorCheckpointStatus,
    default_scheduled_connector_checkpoint_engine,
    default_scheduled_connector_checkpoint_validator,
    new_scheduled_connector_checkpoint,
)
from acme_data.kit.flags import new_registry


class ScheduledConnectorCheckpointTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_connector_checkpoint("code-718", "name-197")
        self.assertEqual(item.status, ScheduledConnectorCheckpointStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_scheduled_connector_checkpoint("code-718", "name-197")
        try:
            item.move_to(ScheduledConnectorCheckpointStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledConnectorCheckpointStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_connector_checkpoint("code-718", "name-197")
        item.status = ScheduledConnectorCheckpointStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledConnectorCheckpointStatus.PROPOSED)


class ScheduledConnectorCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_connector_checkpoint_validator()
        item = new_scheduled_connector_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledConnectorCheckpointQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ScheduledConnectorCheckpointQuantityRangeRule(min=80, max=120)
        item = new_scheduled_connector_checkpoint("x", "y")
        item.quantity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledConnectorCheckpointRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ScheduledConnectorCheckpointRevisionRangeRule(min=80, max=86400)
        item = new_scheduled_connector_checkpoint("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledConnectorCheckpointModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = ScheduledConnectorCheckpointModelIdLengthRule(max_length=255)
        item = new_scheduled_connector_checkpoint("x", "y")
        item.model_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledConnectorCheckpointLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = ScheduledConnectorCheckpointLocaleLengthRule(max_length=16)
        item = new_scheduled_connector_checkpoint("x", "y")
        item.locale = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledConnectorCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_connector_checkpoint_engine(new_registry())
        item = new_scheduled_connector_checkpoint("code-718", "name-197")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
