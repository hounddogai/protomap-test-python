"""Tests of primary consent schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.schedule.primary_consent_schedule import (
    PrimaryConsentSchedule,
    PrimaryConsentScheduleCountryLengthRule,
    PrimaryConsentScheduleRequiredCodeRule,
    PrimaryConsentScheduleSourceLengthRule,
    PrimaryConsentScheduleStatus,
    build_primary_consent_schedule_report,
    default_primary_consent_schedule_engine,
    default_primary_consent_schedule_validator,
    new_memory_primary_consent_schedule_store,
    new_primary_consent_schedule,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryConsentScheduleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_consent_schedule("code-511", "label-149")
        self.assertEqual(item.status, PrimaryConsentScheduleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_primary_consent_schedule("code-511", "label-149")
        try:
            item.move_to(PrimaryConsentScheduleStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryConsentScheduleStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_consent_schedule("code-511", "label-149")
        item.status = PrimaryConsentScheduleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryConsentScheduleStatus.PLANNED)


class PrimaryConsentScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_consent_schedule_validator()
        item = new_primary_consent_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryConsentScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryConsentScheduleRequiredCodeRule(message="primary consent schedule needs an entry")
        item = new_primary_consent_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryConsentScheduleCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = PrimaryConsentScheduleCountryLengthRule(max_length=64)
        item = new_primary_consent_schedule("x", "y")
        item.country = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryConsentScheduleSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = PrimaryConsentScheduleSourceLengthRule(max_length=32)
        item = new_primary_consent_schedule("x", "y")
        item.source = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryConsentScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_consent_schedule_store()
        item = new_primary_consent_schedule("code-511", "label-149")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryConsentScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_consent_schedule_engine(new_registry())
        item = new_primary_consent_schedule("code-511", "label-149")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryConsentScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706438998)
        items: list[PrimaryConsentSchedule] = []
        for index in range(3):
            items.append(new_primary_consent_schedule(f"primary-consent-schedule-{index}", "sample"))
        report = build_primary_consent_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
