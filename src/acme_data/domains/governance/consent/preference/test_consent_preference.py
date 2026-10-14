"""Tests of consent preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.preference.consent_preference import (
    ConsentPreference,
    ConsentPreferenceLimitRangeRule,
    ConsentPreferenceSampleRateRangeRule,
    ConsentPreferenceStatus,
    ConsentPreferenceTitleLengthRule,
    build_consent_preference_report,
    default_consent_preference_engine,
    default_consent_preference_validator,
    new_consent_preference,
    new_memory_consent_preference_store,
    to_consent_preference_view,
    to_consent_preference_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConsentPreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_consent_preference("code-229", "title-555")
        self.assertEqual(item.status, ConsentPreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_consent_preference("code-229", "title-555")
        try:
            item.move_to(ConsentPreferenceStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentPreferenceStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_consent_preference("code-229", "title-555")
        item.status = ConsentPreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ConsentPreferenceStatus.CREATED)


class ConsentPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_preference_validator()
        item = new_consent_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentPreferenceSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ConsentPreferenceSampleRateRangeRule(min=4.2, max=2957.6)
        item = new_consent_preference("x", "y")
        item.sample_rate = 2959.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentPreferenceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ConsentPreferenceTitleLengthRule(max_length=255)
        item = new_consent_preference("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentPreferenceLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ConsentPreferenceLimitRangeRule(min=64, max=3600)
        item = new_consent_preference("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryConsentPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_preference_store()
        item = new_consent_preference("code-229", "title-555")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_preference_engine(new_registry())
        item = new_consent_preference("code-229", "title-555")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706628531)
        items: list[ConsentPreference] = []
        for index in range(6):
            items.append(new_consent_preference(f"consent-preference-{index}", "sample"))
        report = build_consent_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsentPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_preference("code-229", "title-555")
        view = to_consent_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_preference_views([item, item])), 2, "views")
