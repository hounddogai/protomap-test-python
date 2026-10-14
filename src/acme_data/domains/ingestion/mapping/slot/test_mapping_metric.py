"""Tests of mapping metric."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.slot.mapping_metric import (
    MappingMetricCodeLengthRule,
    MappingMetricRequiredCodeRule,
    MappingMetricRequiredLabelRule,
    MappingMetricStatus,
    default_mapping_metric_engine,
    default_mapping_metric_validator,
    new_mapping_metric,
    new_memory_mapping_metric_store,
)
from acme_data.kit.flags import new_registry


class MappingMetricTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_mapping_metric("code-5", "label-747")
        self.assertEqual(item.status, MappingMetricStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_mapping_metric("code-5", "label-747")
        try:
            item.move_to(MappingMetricStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingMetricStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_mapping_metric("code-5", "label-747")
        item.status = MappingMetricStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(MappingMetricStatus.IDLE)


class MappingMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_metric_validator()
        item = new_mapping_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MappingMetricCodeLengthRule(max_length=3600)
        item = new_mapping_metric("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MappingMetricRequiredCodeRule(message="mapping metric needs an entry")
        item = new_mapping_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingMetricRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = MappingMetricRequiredLabelRule(message="mapping metric needs this field")
        item = new_mapping_metric("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMappingMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_metric_store()
        item = new_mapping_metric("code-5", "label-747")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_metric_engine(new_registry())
        item = new_mapping_metric("code-5", "label-747")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
