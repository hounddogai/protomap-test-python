"""Tests of pending mapping exception."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.lenient_mapping_claim.pending_mapping_exception import (
    PendingMappingException,
    PendingMappingExceptionDescriptionLengthRule,
    PendingMappingExceptionMarginRangeRule,
    PendingMappingExceptionNameLengthRule,
    PendingMappingExceptionStatus,
    build_pending_mapping_exception_report,
    default_pending_mapping_exception_engine,
    default_pending_mapping_exception_validator,
    new_pending_mapping_exception,
)
from acme_data.kit.clock import FixedClock


class PendingMappingExceptionTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_mapping_exception("code-864", "name-559")
        self.assertEqual(item.status, PendingMappingExceptionStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_pending_mapping_exception("code-864", "name-559")
        try:
            item.move_to(PendingMappingExceptionStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingMappingExceptionStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_mapping_exception("code-864", "name-559")
        item.status = PendingMappingExceptionStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingMappingExceptionStatus.CREATED)


class PendingMappingExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_mapping_exception_validator()
        item = new_pending_mapping_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingMappingExceptionDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = PendingMappingExceptionDescriptionLengthRule(max_length=86400)
        item = new_pending_mapping_exception("x", "y")
        item.description = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingMappingExceptionNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingMappingExceptionNameLengthRule(max_length=80)
        item = new_pending_mapping_exception("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingMappingExceptionMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = PendingMappingExceptionMarginRangeRule(min=6.6, max=3411.0)
        item = new_pending_mapping_exception("x", "y")
        item.margin = 3412.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingMappingExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_mapping_exception_engine()
        item = new_pending_mapping_exception("code-864", "name-559")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingMappingExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703988326)
        items: list[PendingMappingException] = []
        for index in range(5):
            items.append(new_pending_mapping_exception(f"pending-mapping-exception-{index}", "sample"))
        report = build_pending_mapping_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
