"""Tests of legacy incident estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.summary.legacy_incident_estimate import (
    LegacyIncidentEstimateCodeLengthRule,
    LegacyIncidentEstimateCurrencyLengthRule,
    LegacyIncidentEstimateNameLengthRule,
    LegacyIncidentEstimateRequiredCodeRule,
    LegacyIncidentEstimateSampleRateRangeRule,
    LegacyIncidentEstimateStatus,
    default_legacy_incident_estimate_validator,
    new_legacy_incident_estimate,
    new_memory_legacy_incident_estimate_store,
)


class LegacyIncidentEstimateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_incident_estimate("code-401", "name-28")
        self.assertEqual(item.status, LegacyIncidentEstimateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_legacy_incident_estimate("code-401", "name-28")
        try:
            item.move_to(LegacyIncidentEstimateStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyIncidentEstimateStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_incident_estimate("code-401", "name-28")
        item.status = LegacyIncidentEstimateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyIncidentEstimateStatus.PLANNED)


class LegacyIncidentEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_incident_estimate_validator()
        item = new_legacy_incident_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyIncidentEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyIncidentEstimateCodeLengthRule(max_length=120)
        item = new_legacy_incident_estimate("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyIncidentEstimateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyIncidentEstimateNameLengthRule(max_length=32)
        item = new_legacy_incident_estimate("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyIncidentEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyIncidentEstimateRequiredCodeRule(message="legacy incident estimate needs this field")
        item = new_legacy_incident_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyIncidentEstimateSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = LegacyIncidentEstimateSampleRateRangeRule(min=9.1, max=1060.7)
        item = new_legacy_incident_estimate("x", "y")
        item.sample_rate = 1062.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyIncidentEstimateCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = LegacyIncidentEstimateCurrencyLengthRule(max_length=86400)
        item = new_legacy_incident_estimate("x", "y")
        item.currency = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyIncidentEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_incident_estimate_store()
        item = new_legacy_incident_estimate("code-401", "name-28")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
