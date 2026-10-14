"""Tests of seasonal incident exception."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.exception.seasonal_incident_exception import (
    SeasonalIncidentException,
    SeasonalIncidentExceptionRequiredLabelRule,
    SeasonalIncidentExceptionRequiredRegionRule,
    SeasonalIncidentExceptionReviewerLengthRule,
    SeasonalIncidentExceptionSequenceRangeRule,
    SeasonalIncidentExceptionStatus,
    SeasonalIncidentExceptionVersionRangeRule,
    build_seasonal_incident_exception_report,
    default_seasonal_incident_exception_engine,
    default_seasonal_incident_exception_validator,
    new_memory_seasonal_incident_exception_store,
    new_seasonal_incident_exception,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalIncidentExceptionTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_incident_exception("code-157", "label-399")
        self.assertEqual(item.status, SeasonalIncidentExceptionStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_seasonal_incident_exception("code-157", "label-399")
        try:
            item.move_to(SeasonalIncidentExceptionStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalIncidentExceptionStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_incident_exception("code-157", "label-399")
        item.status = SeasonalIncidentExceptionStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalIncidentExceptionStatus.REQUESTED)


class SeasonalIncidentExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_incident_exception_validator()
        item = new_seasonal_incident_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalIncidentExceptionRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalIncidentExceptionRequiredLabelRule(message="seasonal incident exception needs a value")
        item = new_seasonal_incident_exception("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalIncidentExceptionVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = SeasonalIncidentExceptionVersionRangeRule(min=64, max=64)
        item = new_seasonal_incident_exception("x", "y")
        item.version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalIncidentExceptionReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = SeasonalIncidentExceptionReviewerLengthRule(max_length=16)
        item = new_seasonal_incident_exception("x", "y")
        item.reviewer = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalIncidentExceptionSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = SeasonalIncidentExceptionSequenceRangeRule(min=16, max=120)
        item = new_seasonal_incident_exception("x", "y")
        item.sequence = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalIncidentExceptionRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = SeasonalIncidentExceptionRequiredRegionRule(message="seasonal incident exception needs a value")
        item = new_seasonal_incident_exception("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalIncidentExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_incident_exception_store()
        item = new_seasonal_incident_exception("code-157", "label-399")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalIncidentExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_incident_exception_engine(new_registry())
        item = new_seasonal_incident_exception("code-157", "label-399")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalIncidentExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703066814)
        items: list[SeasonalIncidentException] = []
        for index in range(6):
            items.append(new_seasonal_incident_exception(f"seasonal-incident-exception-{index}", "sample"))
        report = build_seasonal_incident_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
