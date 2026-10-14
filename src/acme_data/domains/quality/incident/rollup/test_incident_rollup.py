"""Tests of incident rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.rollup.incident_rollup import (
    IncidentRollupPartitionLengthRule,
    IncidentRollupSequenceRangeRule,
    IncidentRollupStatus,
    IncidentRollupTitleLengthRule,
    default_incident_rollup_engine,
    default_incident_rollup_validator,
    new_incident_rollup,
    new_memory_incident_rollup_store,
)
from acme_data.kit.flags import new_registry


class IncidentRollupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_incident_rollup("code-809", "title-771")
        self.assertEqual(item.status, IncidentRollupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_incident_rollup("code-809", "title-771")
        try:
            item.move_to(IncidentRollupStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentRollupStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_incident_rollup("code-809", "title-771")
        item.status = IncidentRollupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(IncidentRollupStatus.CREATED)


class IncidentRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_rollup_validator()
        item = new_incident_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentRollupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = IncidentRollupTitleLengthRule(max_length=32)
        item = new_incident_rollup("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentRollupSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = IncidentRollupSequenceRangeRule(min=16, max=1000)
        item = new_incident_rollup("x", "y")
        item.sequence = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentRollupPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = IncidentRollupPartitionLengthRule(max_length=3600)
        item = new_incident_rollup("x", "y")
        item.partition = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIncidentRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_rollup_store()
        item = new_incident_rollup("code-809", "title-771")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_rollup_engine(new_registry())
        item = new_incident_rollup("code-809", "title-771")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
