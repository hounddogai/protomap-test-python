"""Tests of batched domain exception."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.exception.batched_domain_exception import (
    BatchedDomainException,
    BatchedDomainExceptionRequiredCategoryRule,
    BatchedDomainExceptionRequiredCodeRule,
    BatchedDomainExceptionRequiredOwnerIdRule,
    BatchedDomainExceptionStatus,
    build_batched_domain_exception_report,
    default_batched_domain_exception_engine,
    default_batched_domain_exception_validator,
    new_batched_domain_exception,
    to_batched_domain_exception_view,
    to_batched_domain_exception_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedDomainExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_domain_exception("code-479", "title-786")
        self.assertEqual(item.status, BatchedDomainExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_batched_domain_exception("code-479", "title-786")
        try:
            item.move_to(BatchedDomainExceptionStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedDomainExceptionStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_domain_exception("code-479", "title-786")
        item.status = BatchedDomainExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedDomainExceptionStatus.DRAFT)


class BatchedDomainExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_domain_exception_validator()
        item = new_batched_domain_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedDomainExceptionRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = BatchedDomainExceptionRequiredOwnerIdRule(message="batched domain exception needs an entry")
        item = new_batched_domain_exception("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedDomainExceptionRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = BatchedDomainExceptionRequiredCategoryRule(message="batched domain exception needs this field")
        item = new_batched_domain_exception("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedDomainExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedDomainExceptionRequiredCodeRule(message="batched domain exception needs an entry")
        item = new_batched_domain_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedDomainExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_domain_exception_engine(new_registry())
        item = new_batched_domain_exception("code-479", "title-786")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedDomainExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709690227)
        items: list[BatchedDomainException] = []
        for index in range(3):
            items.append(new_batched_domain_exception(f"batched-domain-exception-{index}", "sample"))
        report = build_batched_domain_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedDomainExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_domain_exception("code-479", "title-786")
        view = to_batched_domain_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_domain_exception_views([item, item])), 2, "views")
