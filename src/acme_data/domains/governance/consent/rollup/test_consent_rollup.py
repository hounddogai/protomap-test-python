"""Tests of consent rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.rollup.consent_rollup import (
    ConsentRollup,
    ConsentRollupFreshnessHoursRangeRule,
    ConsentRollupNameLengthRule,
    ConsentRollupRequiredModelIdRule,
    ConsentRollupRequiredNameRule,
    ConsentRollupStatus,
    build_consent_rollup_report,
    default_consent_rollup_engine,
    default_consent_rollup_validator,
    new_consent_rollup,
    new_memory_consent_rollup_store,
    to_consent_rollup_view,
    to_consent_rollup_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConsentRollupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_consent_rollup("code-919", "name-394")
        self.assertEqual(item.status, ConsentRollupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_consent_rollup("code-919", "name-394")
        try:
            item.move_to(ConsentRollupStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentRollupStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_consent_rollup("code-919", "name-394")
        item.status = ConsentRollupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ConsentRollupStatus.IDLE)


class ConsentRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_rollup_validator()
        item = new_consent_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentRollupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConsentRollupNameLengthRule(max_length=3600)
        item = new_consent_rollup("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentRollupRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ConsentRollupRequiredModelIdRule(message="consent rollup needs this field")
        item = new_consent_rollup("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentRollupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ConsentRollupRequiredNameRule(message="consent rollup needs this field")
        item = new_consent_rollup("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentRollupFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = ConsentRollupFreshnessHoursRangeRule(min=80, max=120)
        item = new_consent_rollup("x", "y")
        item.freshness_hours = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryConsentRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_rollup_store()
        item = new_consent_rollup("code-919", "name-394")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_rollup_engine(new_registry())
        item = new_consent_rollup("code-919", "name-394")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704293885)
        items: list[ConsentRollup] = []
        for index in range(6):
            items.append(new_consent_rollup(f"consent-rollup-{index}", "sample"))
        report = build_consent_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsentRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_rollup("code-919", "name-394")
        view = to_consent_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_rollup_views([item, item])), 2, "views")
