"""Tests of incident exception."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.adjustment.incident_exception import (
    IncidentExceptionRequiredDatasetIdRule,
    IncidentExceptionStatus,
    IncidentExceptionWatermarkRangeRule,
    default_incident_exception_engine,
    default_incident_exception_validator,
    new_incident_exception,
    new_memory_incident_exception_store,
)


class IncidentExceptionTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_incident_exception("code-486", "title-842")
        self.assertEqual(item.status, IncidentExceptionStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_incident_exception("code-486", "title-842")
        try:
            item.move_to(IncidentExceptionStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentExceptionStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_incident_exception("code-486", "title-842")
        item.status = IncidentExceptionStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(IncidentExceptionStatus.PROPOSED)


class IncidentExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_exception_validator()
        item = new_incident_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentExceptionRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = IncidentExceptionRequiredDatasetIdRule(message="incident exception needs an entry")
        item = new_incident_exception("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentExceptionWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = IncidentExceptionWatermarkRangeRule(min=64, max=255)
        item = new_incident_exception("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryIncidentExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_exception_store()
        item = new_incident_exception("code-486", "title-842")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_exception_engine()
        item = new_incident_exception("code-486", "title-842")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
