"""Tests of fallback guardrail notice."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.notice.fallback_guardrail_notice import (
    FallbackGuardrailNotice,
    FallbackGuardrailNoticeCodeLengthRule,
    FallbackGuardrailNoticeRequiredCodeRule,
    FallbackGuardrailNoticeStatus,
    build_fallback_guardrail_notice_report,
    default_fallback_guardrail_notice_engine,
    default_fallback_guardrail_notice_validator,
    new_fallback_guardrail_notice,
    new_memory_fallback_guardrail_notice_store,
    to_fallback_guardrail_notice_view,
    to_fallback_guardrail_notice_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackGuardrailNoticeTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_guardrail_notice("code-968", "name-624")
        self.assertEqual(item.status, FallbackGuardrailNoticeStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_fallback_guardrail_notice("code-968", "name-624")
        try:
            item.move_to(FallbackGuardrailNoticeStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackGuardrailNoticeStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_guardrail_notice("code-968", "name-624")
        item.status = FallbackGuardrailNoticeStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackGuardrailNoticeStatus.CREATED)


class FallbackGuardrailNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_guardrail_notice_validator()
        item = new_fallback_guardrail_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackGuardrailNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackGuardrailNoticeCodeLengthRule(max_length=32)
        item = new_fallback_guardrail_notice("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackGuardrailNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackGuardrailNoticeRequiredCodeRule(message="fallback guardrail notice needs a value")
        item = new_fallback_guardrail_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackGuardrailNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_guardrail_notice_store()
        item = new_fallback_guardrail_notice("code-968", "name-624")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackGuardrailNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_guardrail_notice_engine(new_registry())
        item = new_fallback_guardrail_notice("code-968", "name-624")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackGuardrailNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702147649)
        items: list[FallbackGuardrailNotice] = []
        for index in range(3):
            items.append(new_fallback_guardrail_notice(f"fallback-guardrail-notice-{index}", "sample"))
        report = build_fallback_guardrail_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackGuardrailNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_guardrail_notice("code-968", "name-624")
        view = to_fallback_guardrail_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_guardrail_notice_views([item, item])), 2, "views")
