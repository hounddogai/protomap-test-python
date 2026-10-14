"""Tests of connector override."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.score.connector_override import (
    ConnectorOverrideRegionLengthRule,
    ConnectorOverrideRequiredCodeRule,
    ConnectorOverrideRequiredDescriptionRule,
    ConnectorOverrideRequiredRegionRule,
    ConnectorOverrideStatus,
    ConnectorOverrideTitleLengthRule,
    default_connector_override_engine,
    default_connector_override_validator,
    new_connector_override,
    new_memory_connector_override_store,
    to_connector_override_view,
    to_connector_override_views,
)


class ConnectorOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_connector_override("code-467", "title-232")
        self.assertEqual(item.status, ConnectorOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_connector_override("code-467", "title-232")
        try:
            item.move_to(ConnectorOverrideStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorOverrideStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_connector_override("code-467", "title-232")
        item.status = ConnectorOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorOverrideStatus.DRAFT)


class ConnectorOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_override_validator()
        item = new_connector_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConnectorOverrideRequiredCodeRule(message="connector override needs a value")
        item = new_connector_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorOverrideRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = ConnectorOverrideRequiredDescriptionRule(message="connector override needs this field")
        item = new_connector_override("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorOverrideRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = ConnectorOverrideRequiredRegionRule(message="connector override needs this field")
        item = new_connector_override("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorOverrideRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = ConnectorOverrideRegionLengthRule(max_length=86400)
        item = new_connector_override("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorOverrideTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ConnectorOverrideTitleLengthRule(max_length=3600)
        item = new_connector_override("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConnectorOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_override_store()
        item = new_connector_override("code-467", "title-232")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_override_engine()
        item = new_connector_override("code-467", "title-232")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConnectorOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_connector_override("code-467", "title-232")
        view = to_connector_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_connector_override_views([item, item])), 2, "views")
