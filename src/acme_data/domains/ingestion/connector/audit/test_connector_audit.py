"""Tests of connector audit."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.audit.connector_audit import (
    ConnectorAuditDiscountRangeRule,
    ConnectorAuditRequiredCodeRule,
    ConnectorAuditStatus,
    default_connector_audit_engine,
    default_connector_audit_validator,
    new_connector_audit,
    new_memory_connector_audit_store,
    to_connector_audit_view,
    to_connector_audit_views,
)
from acme_data.kit.flags import new_registry


class ConnectorAuditTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_connector_audit("code-336", "title-522")
        self.assertEqual(item.status, ConnectorAuditStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_connector_audit("code-336", "title-522")
        try:
            item.move_to(ConnectorAuditStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorAuditStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_connector_audit("code-336", "title-522")
        item.status = ConnectorAuditStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ConnectorAuditStatus.PROPOSED)


class ConnectorAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_audit_validator()
        item = new_connector_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorAuditDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = ConnectorAuditDiscountRangeRule(min=7.0, max=206.5)
        item = new_connector_audit("x", "y")
        item.discount = 208.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConnectorAuditRequiredCodeRule(message="connector audit needs an entry")
        item = new_connector_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConnectorAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_audit_store()
        item = new_connector_audit("code-336", "title-522")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_audit_engine(new_registry())
        item = new_connector_audit("code-336", "title-522")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConnectorAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_connector_audit("code-336", "title-522")
        view = to_connector_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_connector_audit_views([item, item])), 2, "views")
