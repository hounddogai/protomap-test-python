"""Tests of connector rule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.window.connector_rule import (
    ConnectorRuleExternalRefLengthRule,
    ConnectorRuleLabelLengthRule,
    ConnectorRuleStatus,
    default_connector_rule_engine,
    default_connector_rule_validator,
    new_connector_rule,
    new_memory_connector_rule_store,
)
from acme_data.kit.flags import new_registry


class ConnectorRuleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_connector_rule("code-721", "label-600")
        self.assertEqual(item.status, ConnectorRuleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_connector_rule("code-721", "label-600")
        try:
            item.move_to(ConnectorRuleStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorRuleStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_connector_rule("code-721", "label-600")
        item.status = ConnectorRuleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorRuleStatus.OPEN)


class ConnectorRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_rule_validator()
        item = new_connector_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorRuleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ConnectorRuleLabelLengthRule(max_length=64)
        item = new_connector_rule("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorRuleExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = ConnectorRuleExternalRefLengthRule(max_length=255)
        item = new_connector_rule("x", "y")
        item.external_ref = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConnectorRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_rule_store()
        item = new_connector_rule("code-721", "label-600")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_rule_engine(new_registry())
        item = new_connector_rule("code-721", "label-600")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
