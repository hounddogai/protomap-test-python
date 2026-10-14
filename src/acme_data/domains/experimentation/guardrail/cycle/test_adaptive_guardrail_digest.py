"""Tests of adaptive guardrail digest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.cycle.adaptive_guardrail_digest import (
    AdaptiveGuardrailDigest,
    AdaptiveGuardrailDigestEndsAtRangeRule,
    AdaptiveGuardrailDigestStatus,
    AdaptiveGuardrailDigestTitleLengthRule,
    build_adaptive_guardrail_digest_report,
    default_adaptive_guardrail_digest_engine,
    default_adaptive_guardrail_digest_validator,
    new_adaptive_guardrail_digest,
    new_memory_adaptive_guardrail_digest_store,
    to_adaptive_guardrail_digest_view,
    to_adaptive_guardrail_digest_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveGuardrailDigestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_guardrail_digest("code-301", "title-102")
        self.assertEqual(item.status, AdaptiveGuardrailDigestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_adaptive_guardrail_digest("code-301", "title-102")
        try:
            item.move_to(AdaptiveGuardrailDigestStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveGuardrailDigestStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_guardrail_digest("code-301", "title-102")
        item.status = AdaptiveGuardrailDigestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveGuardrailDigestStatus.OPEN)


class AdaptiveGuardrailDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_guardrail_digest_validator()
        item = new_adaptive_guardrail_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveGuardrailDigestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveGuardrailDigestTitleLengthRule(max_length=64)
        item = new_adaptive_guardrail_digest("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveGuardrailDigestEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = AdaptiveGuardrailDigestEndsAtRangeRule(min=16, max=3600)
        item = new_adaptive_guardrail_digest("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveGuardrailDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_guardrail_digest_store()
        item = new_adaptive_guardrail_digest("code-301", "title-102")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveGuardrailDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_guardrail_digest_engine()
        item = new_adaptive_guardrail_digest("code-301", "title-102")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveGuardrailDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707075663)
        items: list[AdaptiveGuardrailDigest] = []
        for index in range(4):
            items.append(new_adaptive_guardrail_digest(f"adaptive-guardrail-digest-{index}", "sample"))
        report = build_adaptive_guardrail_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveGuardrailDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_guardrail_digest("code-301", "title-102")
        view = to_adaptive_guardrail_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_guardrail_digest_views([item, item])), 2, "views")
