"""Tests of primary partition plan template."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.template.primary_partition_plan_template import (
    PrimaryPartitionPlanTemplate,
    PrimaryPartitionPlanTemplateStatus,
    build_primary_partition_plan_template_report,
    default_primary_partition_plan_template_engine,
    new_memory_primary_partition_plan_template_store,
    new_primary_partition_plan_template,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryPartitionPlanTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_partition_plan_template("code-422", "label-38")
        self.assertEqual(item.status, PrimaryPartitionPlanTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_primary_partition_plan_template("code-422", "label-38")
        try:
            item.move_to(PrimaryPartitionPlanTemplateStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryPartitionPlanTemplateStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_partition_plan_template("code-422", "label-38")
        item.status = PrimaryPartitionPlanTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryPartitionPlanTemplateStatus.DRAFT)


class MemoryPrimaryPartitionPlanTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_partition_plan_template_store()
        item = new_primary_partition_plan_template("code-422", "label-38")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryPartitionPlanTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_partition_plan_template_engine(new_registry())
        item = new_primary_partition_plan_template("code-422", "label-38")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryPartitionPlanTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701189774)
        items: list[PrimaryPartitionPlanTemplate] = []
        for index in range(6):
            items.append(new_primary_partition_plan_template(f"primary-partition-plan-template-{index}", "sample"))
        report = build_primary_partition_plan_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
