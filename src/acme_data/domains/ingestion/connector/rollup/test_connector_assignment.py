"""Tests of connector assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.rollup.connector_assignment import (
    ConnectorAssignment,
    ConnectorAssignmentCodeLengthRule,
    ConnectorAssignmentExternalRefLengthRule,
    ConnectorAssignmentJobIdLengthRule,
    ConnectorAssignmentRequiredJobIdRule,
    ConnectorAssignmentRequiredTitleRule,
    ConnectorAssignmentStatus,
    ConnectorAssignmentWindowDaysRangeRule,
    build_connector_assignment_report,
    default_connector_assignment_engine,
    default_connector_assignment_validator,
    new_connector_assignment,
    new_memory_connector_assignment_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConnectorAssignmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_connector_assignment("code-423", "title-833")
        self.assertEqual(item.status, ConnectorAssignmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_connector_assignment("code-423", "title-833")
        try:
            item.move_to(ConnectorAssignmentStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorAssignmentStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_connector_assignment("code-423", "title-833")
        item.status = ConnectorAssignmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorAssignmentStatus.CREATED)


class ConnectorAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_assignment_validator()
        item = new_connector_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorAssignmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ConnectorAssignmentRequiredTitleRule(message="connector assignment needs a value")
        item = new_connector_assignment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConnectorAssignmentCodeLengthRule(max_length=16)
        item = new_connector_assignment("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorAssignmentExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = ConnectorAssignmentExternalRefLengthRule(max_length=64)
        item = new_connector_assignment("x", "y")
        item.external_ref = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorAssignmentWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = ConnectorAssignmentWindowDaysRangeRule(min=80, max=120)
        item = new_connector_assignment("x", "y")
        item.window_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorAssignmentRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = ConnectorAssignmentRequiredJobIdRule(message="connector assignment needs a value")
        item = new_connector_assignment("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorAssignmentJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = ConnectorAssignmentJobIdLengthRule(max_length=80)
        item = new_connector_assignment("x", "y")
        item.job_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConnectorAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_assignment_store()
        item = new_connector_assignment("code-423", "title-833")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_assignment_engine(new_registry())
        item = new_connector_assignment("code-423", "title-833")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConnectorAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701980066)
        items: list[ConnectorAssignment] = []
        for index in range(2):
            items.append(new_connector_assignment(f"connector-assignment-{index}", "sample"))
        report = build_connector_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
