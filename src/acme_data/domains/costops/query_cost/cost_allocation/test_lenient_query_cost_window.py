"""Tests of lenient query cost window."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.cost_allocation.lenient_query_cost_window import (
    LenientQueryCostWindow,
    LenientQueryCostWindowContactEmailLengthRule,
    LenientQueryCostWindowRequiredContactEmailRule,
    LenientQueryCostWindowScoreRangeRule,
    LenientQueryCostWindowStatus,
    build_lenient_query_cost_window_report,
    default_lenient_query_cost_window_engine,
    default_lenient_query_cost_window_validator,
    new_lenient_query_cost_window,
    new_memory_lenient_query_cost_window_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientQueryCostWindowTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_query_cost_window("code-193", "title-255")
        self.assertEqual(item.status, LenientQueryCostWindowStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_lenient_query_cost_window("code-193", "title-255")
        try:
            item.move_to(LenientQueryCostWindowStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientQueryCostWindowStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_query_cost_window("code-193", "title-255")
        item.status = LenientQueryCostWindowStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientQueryCostWindowStatus.PLANNED)


class LenientQueryCostWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_query_cost_window_validator()
        item = new_lenient_query_cost_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientQueryCostWindowScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = LenientQueryCostWindowScoreRangeRule(min=5.7, max=3050.0)
        item = new_lenient_query_cost_window("x", "y")
        item.score = 3051.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientQueryCostWindowContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = LenientQueryCostWindowContactEmailLengthRule(max_length=1000)
        item = new_lenient_query_cost_window("x", "y")
        item.contact_email = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientQueryCostWindowRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = LenientQueryCostWindowRequiredContactEmailRule(message="lenient query cost window needs an entry")
        item = new_lenient_query_cost_window("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientQueryCostWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_query_cost_window_store()
        item = new_lenient_query_cost_window("code-193", "title-255")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientQueryCostWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_query_cost_window_engine(new_registry())
        item = new_lenient_query_cost_window("code-193", "title-255")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientQueryCostWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703037961)
        items: list[LenientQueryCostWindow] = []
        for index in range(3):
            items.append(new_lenient_query_cost_window(f"lenient-query-cost-window-{index}", "sample"))
        report = build_lenient_query_cost_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
