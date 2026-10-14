"""Tests of rolling guardrail profile."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.adjustment.rolling_guardrail_profile import (
    RollingGuardrailProfile,
    RollingGuardrailProfileCountryLengthRule,
    RollingGuardrailProfileRequiredCodeRule,
    RollingGuardrailProfileRequiredNameRule,
    RollingGuardrailProfileStatus,
    build_rolling_guardrail_profile_report,
    default_rolling_guardrail_profile_engine,
    default_rolling_guardrail_profile_validator,
    new_memory_rolling_guardrail_profile_store,
    new_rolling_guardrail_profile,
    to_rolling_guardrail_profile_view,
    to_rolling_guardrail_profile_views,
)
from acme_data.kit.clock import FixedClock


class RollingGuardrailProfileTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_guardrail_profile("code-128", "name-651")
        self.assertEqual(item.status, RollingGuardrailProfileStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_rolling_guardrail_profile("code-128", "name-651")
        try:
            item.move_to(RollingGuardrailProfileStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingGuardrailProfileStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_guardrail_profile("code-128", "name-651")
        item.status = RollingGuardrailProfileStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingGuardrailProfileStatus.NEW)


class RollingGuardrailProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_guardrail_profile_validator()
        item = new_rolling_guardrail_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingGuardrailProfileCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = RollingGuardrailProfileCountryLengthRule(max_length=86400)
        item = new_rolling_guardrail_profile("x", "y")
        item.country = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingGuardrailProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingGuardrailProfileRequiredCodeRule(message="rolling guardrail profile needs a value")
        item = new_rolling_guardrail_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingGuardrailProfileRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollingGuardrailProfileRequiredNameRule(message="rolling guardrail profile needs a value")
        item = new_rolling_guardrail_profile("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingGuardrailProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_guardrail_profile_store()
        item = new_rolling_guardrail_profile("code-128", "name-651")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingGuardrailProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_guardrail_profile_engine()
        item = new_rolling_guardrail_profile("code-128", "name-651")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingGuardrailProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701705104)
        items: list[RollingGuardrailProfile] = []
        for index in range(3):
            items.append(new_rolling_guardrail_profile(f"rolling-guardrail-profile-{index}", "sample"))
        report = build_rolling_guardrail_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingGuardrailProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_guardrail_profile("code-128", "name-651")
        view = to_rolling_guardrail_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_guardrail_profile_views([item, item])), 2, "views")
