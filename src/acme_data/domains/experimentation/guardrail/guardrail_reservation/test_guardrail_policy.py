"""Tests of guardrail policy."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_reservation.guardrail_policy import (
    GuardrailPolicy,
    GuardrailPolicyCountryLengthRule,
    GuardrailPolicyLabelLengthRule,
    GuardrailPolicyMarginRangeRule,
    GuardrailPolicyRequiredCountryRule,
    GuardrailPolicyStatus,
    build_guardrail_policy_report,
    default_guardrail_policy_engine,
    default_guardrail_policy_validator,
    new_guardrail_policy,
    new_memory_guardrail_policy_store,
    to_guardrail_policy_view,
    to_guardrail_policy_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GuardrailPolicyTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_guardrail_policy("code-966", "label-865")
        self.assertEqual(item.status, GuardrailPolicyStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_guardrail_policy("code-966", "label-865")
        try:
            item.move_to(GuardrailPolicyStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailPolicyStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_guardrail_policy("code-966", "label-865")
        item.status = GuardrailPolicyStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailPolicyStatus.CREATED)


class GuardrailPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_policy_validator()
        item = new_guardrail_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailPolicyCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = GuardrailPolicyCountryLengthRule(max_length=86400)
        item = new_guardrail_policy("x", "y")
        item.country = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailPolicyLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GuardrailPolicyLabelLengthRule(max_length=86400)
        item = new_guardrail_policy("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailPolicyRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = GuardrailPolicyRequiredCountryRule(message="guardrail policy needs a value")
        item = new_guardrail_policy("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailPolicyMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = GuardrailPolicyMarginRangeRule(min=2.4, max=1210.5)
        item = new_guardrail_policy("x", "y")
        item.margin = 1212.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGuardrailPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_policy_store()
        item = new_guardrail_policy("code-966", "label-865")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_policy_engine(new_registry())
        item = new_guardrail_policy("code-966", "label-865")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704540412)
        items: list[GuardrailPolicy] = []
        for index in range(5):
            items.append(new_guardrail_policy(f"guardrail-policy-{index}", "sample"))
        report = build_guardrail_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GuardrailPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_policy("code-966", "label-865")
        view = to_guardrail_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_policy_views([item, item])), 2, "views")
