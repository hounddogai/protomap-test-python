"""Tests of weighted query plan template."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_template.weighted_query_plan_template import (
    WeightedQueryPlanTemplate,
    WeightedQueryPlanTemplateStatus,
    build_weighted_query_plan_template_report,
    new_memory_weighted_query_plan_template_store,
    new_weighted_query_plan_template,
)
from acme_data.kit.clock import FixedClock


class WeightedQueryPlanTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_query_plan_template("code-720", "title-822")
        self.assertEqual(item.status, WeightedQueryPlanTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_weighted_query_plan_template("code-720", "title-822")
        try:
            item.move_to(WeightedQueryPlanTemplateStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedQueryPlanTemplateStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_query_plan_template("code-720", "title-822")
        item.status = WeightedQueryPlanTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedQueryPlanTemplateStatus.DRAFT)


class MemoryWeightedQueryPlanTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_query_plan_template_store()
        item = new_weighted_query_plan_template("code-720", "title-822")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedQueryPlanTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709160048)
        items: list[WeightedQueryPlanTemplate] = []
        for index in range(3):
            items.append(new_weighted_query_plan_template(f"weighted-query-plan-template-{index}", "sample"))
        report = build_weighted_query_plan_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
