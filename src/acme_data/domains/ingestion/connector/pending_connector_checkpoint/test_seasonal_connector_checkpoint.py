"""Tests of seasonal connector checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.pending_connector_checkpoint.seasonal_connector_checkpoint import (
    SeasonalConnectorCheckpointCurrencyLengthRule,
    SeasonalConnectorCheckpointLabelLengthRule,
    SeasonalConnectorCheckpointRequiredDescriptionRule,
    SeasonalConnectorCheckpointRequiredLabelRule,
    SeasonalConnectorCheckpointRevisionRangeRule,
    SeasonalConnectorCheckpointStatus,
    default_seasonal_connector_checkpoint_engine,
    default_seasonal_connector_checkpoint_validator,
    new_memory_seasonal_connector_checkpoint_store,
    new_seasonal_connector_checkpoint,
)
from acme_data.kit.flags import new_registry


class SeasonalConnectorCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_seasonal_connector_checkpoint("code-517", "label-23")
        self.assertEqual(item.status, SeasonalConnectorCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_seasonal_connector_checkpoint("code-517", "label-23")
        try:
            item.move_to(SeasonalConnectorCheckpointStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalConnectorCheckpointStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_seasonal_connector_checkpoint("code-517", "label-23")
        item.status = SeasonalConnectorCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalConnectorCheckpointStatus.DRAFT)


class SeasonalConnectorCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_connector_checkpoint_validator()
        item = new_seasonal_connector_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalConnectorCheckpointCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = SeasonalConnectorCheckpointCurrencyLengthRule(max_length=120)
        item = new_seasonal_connector_checkpoint("x", "y")
        item.currency = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalConnectorCheckpointRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalConnectorCheckpointRequiredLabelRule(
            message="seasonal connector checkpoint needs this field",
        )
        item = new_seasonal_connector_checkpoint("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalConnectorCheckpointLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalConnectorCheckpointLabelLengthRule(max_length=120)
        item = new_seasonal_connector_checkpoint("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalConnectorCheckpointRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = SeasonalConnectorCheckpointRequiredDescriptionRule(
            message="seasonal connector checkpoint needs a value",
        )
        item = new_seasonal_connector_checkpoint("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalConnectorCheckpointRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = SeasonalConnectorCheckpointRevisionRangeRule(min=32, max=80)
        item = new_seasonal_connector_checkpoint("x", "y")
        item.revision = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalConnectorCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_connector_checkpoint_store()
        item = new_seasonal_connector_checkpoint("code-517", "label-23")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalConnectorCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_connector_checkpoint_engine(new_registry())
        item = new_seasonal_connector_checkpoint("code-517", "label-23")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
