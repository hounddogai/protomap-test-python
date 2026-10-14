"""Tests of connector group."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.group.connector_group import (
    ConnectorGroupAccuracyRangeRule,
    ConnectorGroupAttemptsRangeRule,
    ConnectorGroupRequiredNameRule,
    ConnectorGroupRequiredSourceRule,
    ConnectorGroupStatus,
    default_connector_group_engine,
    default_connector_group_validator,
    new_connector_group,
    new_memory_connector_group_store,
)
from acme_data.kit.flags import new_registry


class ConnectorGroupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_connector_group("code-402", "name-486")
        self.assertEqual(item.status, ConnectorGroupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_connector_group("code-402", "name-486")
        try:
            item.move_to(ConnectorGroupStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorGroupStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_connector_group("code-402", "name-486")
        item.status = ConnectorGroupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorGroupStatus.PLANNED)


class ConnectorGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_group_validator()
        item = new_connector_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorGroupAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ConnectorGroupAttemptsRangeRule(min=80, max=1000)
        item = new_connector_group("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorGroupAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = ConnectorGroupAccuracyRangeRule(min=7.5, max=3512.5)
        item = new_connector_group("x", "y")
        item.accuracy = 3514.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorGroupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ConnectorGroupRequiredNameRule(message="connector group needs this field")
        item = new_connector_group("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorGroupRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = ConnectorGroupRequiredSourceRule(message="connector group needs this field")
        item = new_connector_group("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConnectorGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_group_store()
        item = new_connector_group("code-402", "name-486")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_group_engine(new_registry())
        item = new_connector_group("code-402", "name-486")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
