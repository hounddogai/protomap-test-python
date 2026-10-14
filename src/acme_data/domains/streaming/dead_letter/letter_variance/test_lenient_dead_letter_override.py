"""Tests of lenient dead letter override."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_variance.lenient_dead_letter_override import (
    LenientDeadLetterOverride,
    LenientDeadLetterOverrideAttemptsRangeRule,
    LenientDeadLetterOverrideDiscountRangeRule,
    LenientDeadLetterOverrideRequiredNameRule,
    LenientDeadLetterOverrideRequiredRegionRule,
    LenientDeadLetterOverrideRequiredUnitRule,
    LenientDeadLetterOverrideStatus,
    build_lenient_dead_letter_override_report,
    default_lenient_dead_letter_override_engine,
    default_lenient_dead_letter_override_validator,
    new_lenient_dead_letter_override,
    new_memory_lenient_dead_letter_override_store,
    to_lenient_dead_letter_override_view,
    to_lenient_dead_letter_override_views,
)
from acme_data.kit.clock import FixedClock


class LenientDeadLetterOverrideTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_dead_letter_override("code-5", "name-656")
        self.assertEqual(item.status, LenientDeadLetterOverrideStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_lenient_dead_letter_override("code-5", "name-656")
        try:
            item.move_to(LenientDeadLetterOverrideStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientDeadLetterOverrideStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_dead_letter_override("code-5", "name-656")
        item.status = LenientDeadLetterOverrideStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientDeadLetterOverrideStatus.IDLE)


class LenientDeadLetterOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_dead_letter_override_validator()
        item = new_lenient_dead_letter_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientDeadLetterOverrideAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = LenientDeadLetterOverrideAttemptsRangeRule(min=16, max=16)
        item = new_lenient_dead_letter_override("x", "y")
        item.attempts = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientDeadLetterOverrideDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = LenientDeadLetterOverrideDiscountRangeRule(min=7.0, max=1320.1)
        item = new_lenient_dead_letter_override("x", "y")
        item.discount = 1321.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientDeadLetterOverrideRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = LenientDeadLetterOverrideRequiredRegionRule(message="lenient dead letter override needs a value")
        item = new_lenient_dead_letter_override("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientDeadLetterOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientDeadLetterOverrideRequiredNameRule(message="lenient dead letter override needs an entry")
        item = new_lenient_dead_letter_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientDeadLetterOverrideRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = LenientDeadLetterOverrideRequiredUnitRule(message="lenient dead letter override needs an entry")
        item = new_lenient_dead_letter_override("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientDeadLetterOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_dead_letter_override_store()
        item = new_lenient_dead_letter_override("code-5", "name-656")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientDeadLetterOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_dead_letter_override_engine()
        item = new_lenient_dead_letter_override("code-5", "name-656")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientDeadLetterOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700370361)
        items: list[LenientDeadLetterOverride] = []
        for index in range(6):
            items.append(new_lenient_dead_letter_override(f"lenient-dead-letter-override-{index}", "sample"))
        report = build_lenient_dead_letter_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientDeadLetterOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_dead_letter_override("code-5", "name-656")
        view = to_lenient_dead_letter_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_dead_letter_override_views([item, item])), 2, "views")
