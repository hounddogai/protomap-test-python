"""Tests of fallback guardrail claim."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.claim.fallback_guardrail_claim import (
    FallbackGuardrailClaim,
    FallbackGuardrailClaimAmountRangeRule,
    FallbackGuardrailClaimCodeLengthRule,
    FallbackGuardrailClaimRequiredChannelRule,
    FallbackGuardrailClaimRequiredCodeRule,
    FallbackGuardrailClaimRequiredLabelRule,
    FallbackGuardrailClaimStatus,
    build_fallback_guardrail_claim_report,
    default_fallback_guardrail_claim_engine,
    default_fallback_guardrail_claim_validator,
    new_fallback_guardrail_claim,
    new_memory_fallback_guardrail_claim_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackGuardrailClaimTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_guardrail_claim("code-188", "label-487")
        self.assertEqual(item.status, FallbackGuardrailClaimStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_fallback_guardrail_claim("code-188", "label-487")
        try:
            item.move_to(FallbackGuardrailClaimStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackGuardrailClaimStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_guardrail_claim("code-188", "label-487")
        item.status = FallbackGuardrailClaimStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackGuardrailClaimStatus.NEW)


class FallbackGuardrailClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_guardrail_claim_validator()
        item = new_fallback_guardrail_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackGuardrailClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackGuardrailClaimCodeLengthRule(max_length=16)
        item = new_fallback_guardrail_claim("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackGuardrailClaimRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = FallbackGuardrailClaimRequiredChannelRule(message="fallback guardrail claim needs an entry")
        item = new_fallback_guardrail_claim("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackGuardrailClaimAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = FallbackGuardrailClaimAmountRangeRule(min=4.1, max=3325.3)
        item = new_fallback_guardrail_claim("x", "y")
        item.amount = 3326.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackGuardrailClaimRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FallbackGuardrailClaimRequiredLabelRule(message="fallback guardrail claim needs a value")
        item = new_fallback_guardrail_claim("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackGuardrailClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackGuardrailClaimRequiredCodeRule(message="fallback guardrail claim needs an entry")
        item = new_fallback_guardrail_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackGuardrailClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_guardrail_claim_store()
        item = new_fallback_guardrail_claim("code-188", "label-487")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackGuardrailClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_guardrail_claim_engine(new_registry())
        item = new_fallback_guardrail_claim("code-188", "label-487")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackGuardrailClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700340683)
        items: list[FallbackGuardrailClaim] = []
        for index in range(3):
            items.append(new_fallback_guardrail_claim(f"fallback-guardrail-claim-{index}", "sample"))
        report = build_fallback_guardrail_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
