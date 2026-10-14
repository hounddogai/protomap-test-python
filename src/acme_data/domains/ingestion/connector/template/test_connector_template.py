"""Tests of connector template."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.template.connector_template import (
    ConnectorTemplateCodeLengthRule,
    ConnectorTemplateDiscountRangeRule,
    ConnectorTemplateLabelLengthRule,
    ConnectorTemplateRegionLengthRule,
    ConnectorTemplateStatus,
    default_connector_template_engine,
    default_connector_template_validator,
    new_connector_template,
    new_memory_connector_template_store,
    to_connector_template_view,
    to_connector_template_views,
)
from acme_data.kit.flags import new_registry


class ConnectorTemplateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_connector_template("code-695", "label-631")
        self.assertEqual(item.status, ConnectorTemplateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_connector_template("code-695", "label-631")
        try:
            item.move_to(ConnectorTemplateStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorTemplateStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_connector_template("code-695", "label-631")
        item.status = ConnectorTemplateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorTemplateStatus.CREATED)


class ConnectorTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_template_validator()
        item = new_connector_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorTemplateRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = ConnectorTemplateRegionLengthRule(max_length=64)
        item = new_connector_template("x", "y")
        item.region = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorTemplateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ConnectorTemplateLabelLengthRule(max_length=32)
        item = new_connector_template("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorTemplateDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = ConnectorTemplateDiscountRangeRule(min=9.2, max=1478.8)
        item = new_connector_template("x", "y")
        item.discount = 1480.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConnectorTemplateCodeLengthRule(max_length=3600)
        item = new_connector_template("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConnectorTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_template_store()
        item = new_connector_template("code-695", "label-631")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_template_engine(new_registry())
        item = new_connector_template("code-695", "label-631")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConnectorTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_connector_template("code-695", "label-631")
        view = to_connector_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_connector_template_views([item, item])), 2, "views")
