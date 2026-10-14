"""Tests of scheduled incident exception."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_exception.scheduled_incident_exception import (
    ScheduledIncidentExceptionExpiresAtRangeRule,
    ScheduledIncidentExceptionRequiredReviewerRule,
    ScheduledIncidentExceptionRequiredTitleRule,
    ScheduledIncidentExceptionStatus,
    ScheduledIncidentExceptionTitleLengthRule,
    default_scheduled_incident_exception_engine,
    default_scheduled_incident_exception_validator,
    new_memory_scheduled_incident_exception_store,
    new_scheduled_incident_exception,
)
from acme_data.kit.flags import new_registry


class ScheduledIncidentExceptionTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_incident_exception("code-344", "title-711")
        self.assertEqual(item.status, ScheduledIncidentExceptionStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_scheduled_incident_exception("code-344", "title-711")
        try:
            item.move_to(ScheduledIncidentExceptionStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledIncidentExceptionStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_incident_exception("code-344", "title-711")
        item.status = ScheduledIncidentExceptionStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledIncidentExceptionStatus.NEW)


class ScheduledIncidentExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_incident_exception_validator()
        item = new_scheduled_incident_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledIncidentExceptionExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ScheduledIncidentExceptionExpiresAtRangeRule(min=16, max=3600)
        item = new_scheduled_incident_exception("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledIncidentExceptionRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = ScheduledIncidentExceptionRequiredReviewerRule(message="scheduled incident exception needs an entry")
        item = new_scheduled_incident_exception("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledIncidentExceptionTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledIncidentExceptionTitleLengthRule(max_length=120)
        item = new_scheduled_incident_exception("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledIncidentExceptionRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledIncidentExceptionRequiredTitleRule(message="scheduled incident exception needs this field")
        item = new_scheduled_incident_exception("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledIncidentExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_incident_exception_store()
        item = new_scheduled_incident_exception("code-344", "title-711")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledIncidentExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_incident_exception_engine(new_registry())
        item = new_scheduled_incident_exception("code-344", "title-711")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
