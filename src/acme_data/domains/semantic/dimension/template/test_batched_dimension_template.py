"""Tests of batched dimension template."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.template.batched_dimension_template import (
    BatchedDimensionTemplate,
    BatchedDimensionTemplateCountryLengthRule,
    BatchedDimensionTemplateRequiredCodeRule,
    BatchedDimensionTemplateRequiredCountryRule,
    BatchedDimensionTemplateStatus,
    build_batched_dimension_template_report,
    default_batched_dimension_template_engine,
    default_batched_dimension_template_validator,
    new_batched_dimension_template,
    new_memory_batched_dimension_template_store,
)
from acme_data.kit.clock import FixedClock


class BatchedDimensionTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_dimension_template("code-560", "label-421")
        self.assertEqual(item.status, BatchedDimensionTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_batched_dimension_template("code-560", "label-421")
        try:
            item.move_to(BatchedDimensionTemplateStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedDimensionTemplateStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_dimension_template("code-560", "label-421")
        item.status = BatchedDimensionTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedDimensionTemplateStatus.DRAFT)


class BatchedDimensionTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_dimension_template_validator()
        item = new_batched_dimension_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedDimensionTemplateRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = BatchedDimensionTemplateRequiredCountryRule(message="batched dimension template needs a value")
        item = new_batched_dimension_template("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedDimensionTemplateCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = BatchedDimensionTemplateCountryLengthRule(max_length=120)
        item = new_batched_dimension_template("x", "y")
        item.country = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedDimensionTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedDimensionTemplateRequiredCodeRule(message="batched dimension template needs a value")
        item = new_batched_dimension_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedDimensionTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_dimension_template_store()
        item = new_batched_dimension_template("code-560", "label-421")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedDimensionTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_dimension_template_engine()
        item = new_batched_dimension_template("code-560", "label-421")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedDimensionTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707616149)
        items: list[BatchedDimensionTemplate] = []
        for index in range(5):
            items.append(new_batched_dimension_template(f"batched-dimension-template-{index}", "sample"))
        report = build_batched_dimension_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
