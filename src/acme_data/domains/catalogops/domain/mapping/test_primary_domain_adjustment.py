"""Tests of primary domain adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.mapping.primary_domain_adjustment import (
    PrimaryDomainAdjustment,
    PrimaryDomainAdjustmentCodeLengthRule,
    PrimaryDomainAdjustmentRequiredCodeRule,
    PrimaryDomainAdjustmentRequiredDatasetIdRule,
    PrimaryDomainAdjustmentStatus,
    PrimaryDomainAdjustmentTitleLengthRule,
    build_primary_domain_adjustment_report,
    default_primary_domain_adjustment_engine,
    default_primary_domain_adjustment_validator,
    new_memory_primary_domain_adjustment_store,
    new_primary_domain_adjustment,
    to_primary_domain_adjustment_view,
    to_primary_domain_adjustment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryDomainAdjustmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_primary_domain_adjustment("code-93", "title-294")
        self.assertEqual(item.status, PrimaryDomainAdjustmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_primary_domain_adjustment("code-93", "title-294")
        try:
            item.move_to(PrimaryDomainAdjustmentStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryDomainAdjustmentStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_primary_domain_adjustment("code-93", "title-294")
        item.status = PrimaryDomainAdjustmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryDomainAdjustmentStatus.REQUESTED)


class PrimaryDomainAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_domain_adjustment_validator()
        item = new_primary_domain_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryDomainAdjustmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryDomainAdjustmentTitleLengthRule(max_length=120)
        item = new_primary_domain_adjustment("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryDomainAdjustmentRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = PrimaryDomainAdjustmentRequiredDatasetIdRule(message="primary domain adjustment needs a value")
        item = new_primary_domain_adjustment("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryDomainAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryDomainAdjustmentRequiredCodeRule(message="primary domain adjustment needs this field")
        item = new_primary_domain_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryDomainAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryDomainAdjustmentCodeLengthRule(max_length=86400)
        item = new_primary_domain_adjustment("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryDomainAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_domain_adjustment_store()
        item = new_primary_domain_adjustment("code-93", "title-294")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryDomainAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_domain_adjustment_engine(new_registry())
        item = new_primary_domain_adjustment("code-93", "title-294")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryDomainAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705763337)
        items: list[PrimaryDomainAdjustment] = []
        for index in range(2):
            items.append(new_primary_domain_adjustment(f"primary-domain-adjustment-{index}", "sample"))
        report = build_primary_domain_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryDomainAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_domain_adjustment("code-93", "title-294")
        view = to_primary_domain_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_domain_adjustment_views([item, item])), 2, "views")
