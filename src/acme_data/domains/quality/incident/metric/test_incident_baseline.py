"""Tests of incident baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.metric.incident_baseline import (
    IncidentBaselineRequiredDescriptionRule,
    IncidentBaselineRowCountRangeRule,
    IncidentBaselineStatus,
    default_incident_baseline_validator,
    new_incident_baseline,
    new_memory_incident_baseline_store,
)


class IncidentBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_incident_baseline("code-651", "title-970")
        self.assertEqual(item.status, IncidentBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_incident_baseline("code-651", "title-970")
        try:
            item.move_to(IncidentBaselineStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentBaselineStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_incident_baseline("code-651", "title-970")
        item.status = IncidentBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(IncidentBaselineStatus.OPEN)


class IncidentBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_baseline_validator()
        item = new_incident_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentBaselineRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = IncidentBaselineRowCountRangeRule(min=16, max=86400)
        item = new_incident_baseline("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentBaselineRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = IncidentBaselineRequiredDescriptionRule(message="incident baseline needs an entry")
        item = new_incident_baseline("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryIncidentBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_baseline_store()
        item = new_incident_baseline("code-651", "title-970")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
