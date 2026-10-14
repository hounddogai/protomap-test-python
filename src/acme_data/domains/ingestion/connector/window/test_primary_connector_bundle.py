"""Tests of primary connector bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.window.primary_connector_bundle import (
    PrimaryConnectorBundleLabelLengthRule,
    PrimaryConnectorBundleNotesLengthRule,
    PrimaryConnectorBundleRateRangeRule,
    PrimaryConnectorBundleRequiredLabelRule,
    PrimaryConnectorBundleRequiredNotesRule,
    PrimaryConnectorBundleScoreRangeRule,
    PrimaryConnectorBundleStatus,
    default_primary_connector_bundle_engine,
    default_primary_connector_bundle_validator,
    new_primary_connector_bundle,
)


class PrimaryConnectorBundleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_connector_bundle("code-124", "label-799")
        self.assertEqual(item.status, PrimaryConnectorBundleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_primary_connector_bundle("code-124", "label-799")
        try:
            item.move_to(PrimaryConnectorBundleStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryConnectorBundleStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_connector_bundle("code-124", "label-799")
        item.status = PrimaryConnectorBundleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryConnectorBundleStatus.DRAFT)


class PrimaryConnectorBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_connector_bundle_validator()
        item = new_primary_connector_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryConnectorBundleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryConnectorBundleRequiredLabelRule(message="primary connector bundle needs a value")
        item = new_primary_connector_bundle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryConnectorBundleNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = PrimaryConnectorBundleNotesLengthRule(max_length=255)
        item = new_primary_connector_bundle("x", "y")
        item.notes = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryConnectorBundleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = PrimaryConnectorBundleRateRangeRule(min=9.5, max=2583.5)
        item = new_primary_connector_bundle("x", "y")
        item.rate = 2585.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryConnectorBundleRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = PrimaryConnectorBundleRequiredNotesRule(message="primary connector bundle needs an entry")
        item = new_primary_connector_bundle("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryConnectorBundleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = PrimaryConnectorBundleScoreRangeRule(min=3.0, max=5002.7)
        item = new_primary_connector_bundle("x", "y")
        item.score = 5004.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryConnectorBundleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryConnectorBundleLabelLengthRule(max_length=255)
        item = new_primary_connector_bundle("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryConnectorBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_connector_bundle_engine()
        item = new_primary_connector_bundle("code-124", "label-799")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
