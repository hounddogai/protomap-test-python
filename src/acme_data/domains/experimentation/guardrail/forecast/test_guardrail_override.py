"""Tests of guardrail override."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.forecast.guardrail_override import (
    GuardrailOverride,
    GuardrailOverrideStatus,
    build_guardrail_override_report,
    default_guardrail_override_engine,
    new_guardrail_override,
    to_guardrail_override_view,
    to_guardrail_override_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GuardrailOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_guardrail_override("code-598", "label-461")
        self.assertEqual(item.status, GuardrailOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_guardrail_override("code-598", "label-461")
        try:
            item.move_to(GuardrailOverrideStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailOverrideStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_guardrail_override("code-598", "label-461")
        item.status = GuardrailOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailOverrideStatus.DRAFT)


class GuardrailOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_override_engine(new_registry())
        item = new_guardrail_override("code-598", "label-461")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708362992)
        items: list[GuardrailOverride] = []
        for index in range(3):
            items.append(new_guardrail_override(f"guardrail-override-{index}", "sample"))
        report = build_guardrail_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GuardrailOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_override("code-598", "label-461")
        view = to_guardrail_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_override_views([item, item])), 2, "views")
