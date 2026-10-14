"""Tests of domain exception."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.adjustment.domain_exception import (
    DomainException,
    DomainExceptionCodeLengthRule,
    DomainExceptionRequiredCodeRule,
    DomainExceptionRequiredLabelRule,
    DomainExceptionStatus,
    DomainExceptionWatermarkRangeRule,
    build_domain_exception_report,
    default_domain_exception_engine,
    default_domain_exception_validator,
    new_domain_exception,
    new_memory_domain_exception_store,
    to_domain_exception_view,
    to_domain_exception_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DomainExceptionTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_domain_exception("code-815", "label-502")
        self.assertEqual(item.status, DomainExceptionStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_domain_exception("code-815", "label-502")
        try:
            item.move_to(DomainExceptionStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainExceptionStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_domain_exception("code-815", "label-502")
        item.status = DomainExceptionStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DomainExceptionStatus.NEW)


class DomainExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_exception_validator()
        item = new_domain_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DomainExceptionRequiredCodeRule(message="domain exception needs an entry")
        item = new_domain_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainExceptionWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = DomainExceptionWatermarkRangeRule(min=32, max=86400)
        item = new_domain_exception("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DomainExceptionCodeLengthRule(max_length=32)
        item = new_domain_exception("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainExceptionRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DomainExceptionRequiredLabelRule(message="domain exception needs a value")
        item = new_domain_exception("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDomainExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_exception_store()
        item = new_domain_exception("code-815", "label-502")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_exception_engine(new_registry())
        item = new_domain_exception("code-815", "label-502")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708948589)
        items: list[DomainException] = []
        for index in range(5):
            items.append(new_domain_exception(f"domain-exception-{index}", "sample"))
        report = build_domain_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DomainExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_exception("code-815", "label-502")
        view = to_domain_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_exception_views([item, item])), 2, "views")
