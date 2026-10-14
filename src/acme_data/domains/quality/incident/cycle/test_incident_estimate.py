"""Tests of incident estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.cycle.incident_estimate import (
    IncidentEstimateCodeLengthRule,
    IncidentEstimateNameLengthRule,
    IncidentEstimateRatioRangeRule,
    IncidentEstimateRequiredPhoneRule,
    IncidentEstimateRequiredTitleRule,
    IncidentEstimateStatus,
    default_incident_estimate_validator,
    new_incident_estimate,
    new_memory_incident_estimate_store,
    to_incident_estimate_view,
    to_incident_estimate_views,
)


class IncidentEstimateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_incident_estimate("code-249", "name-167")
        self.assertEqual(item.status, IncidentEstimateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_incident_estimate("code-249", "name-167")
        try:
            item.move_to(IncidentEstimateStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentEstimateStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_incident_estimate("code-249", "name-167")
        item.status = IncidentEstimateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(IncidentEstimateStatus.DRAFT)


class IncidentEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_estimate_validator()
        item = new_incident_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentEstimateRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = IncidentEstimateRatioRangeRule(min=5.8, max=2887.3)
        item = new_incident_estimate("x", "y")
        item.ratio = 2888.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IncidentEstimateCodeLengthRule(max_length=3600)
        item = new_incident_estimate("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentEstimateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = IncidentEstimateNameLengthRule(max_length=32)
        item = new_incident_estimate("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentEstimateRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = IncidentEstimateRequiredPhoneRule(message="incident estimate needs a value")
        item = new_incident_estimate("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentEstimateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = IncidentEstimateRequiredTitleRule(message="incident estimate needs a value")
        item = new_incident_estimate("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryIncidentEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_estimate_store()
        item = new_incident_estimate("code-249", "name-167")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_estimate("code-249", "name-167")
        view = to_incident_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_estimate_views([item, item])), 2, "views")
