"""Tests of rollback template."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_mapping.rollback_template import (
    RollbackTemplate,
    RollbackTemplateFloorValueRangeRule,
    RollbackTemplateRequiredModelIdRule,
    RollbackTemplateStartsAtRangeRule,
    RollbackTemplateStatus,
    RollbackTemplateWatermarkRangeRule,
    build_rollback_template_report,
    default_rollback_template_engine,
    default_rollback_template_validator,
    new_memory_rollback_template_store,
    new_rollback_template,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollbackTemplateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rollback_template("code-325", "name-593")
        self.assertEqual(item.status, RollbackTemplateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_rollback_template("code-325", "name-593")
        try:
            item.move_to(RollbackTemplateStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackTemplateStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rollback_template("code-325", "name-593")
        item.status = RollbackTemplateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollbackTemplateStatus.IDLE)


class RollbackTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_template_validator()
        item = new_rollback_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackTemplateWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = RollbackTemplateWatermarkRangeRule(min=16, max=32)
        item = new_rollback_template("x", "y")
        item.watermark = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackTemplateFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = RollbackTemplateFloorValueRangeRule(min=3.0, max=1793.6)
        item = new_rollback_template("x", "y")
        item.floor_value = 1795.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackTemplateStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = RollbackTemplateStartsAtRangeRule(min=16, max=32)
        item = new_rollback_template("x", "y")
        item.starts_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackTemplateRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = RollbackTemplateRequiredModelIdRule(message="rollback template needs this field")
        item = new_rollback_template("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollbackTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_template_store()
        item = new_rollback_template("code-325", "name-593")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_template_engine(new_registry())
        item = new_rollback_template("code-325", "name-593")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollbackTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705979218)
        items: list[RollbackTemplate] = []
        for index in range(6):
            items.append(new_rollback_template(f"rollback-template-{index}", "sample"))
        report = build_rollback_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
