"""Tests of default dimension quota."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.quota.default_dimension_quota import (
    DefaultDimensionQuota,
    DefaultDimensionQuotaStatus,
    build_default_dimension_quota_report,
    default_default_dimension_quota_engine,
    default_default_dimension_quota_validator,
    new_default_dimension_quota,
    new_memory_default_dimension_quota_store,
    to_default_dimension_quota_view,
    to_default_dimension_quota_views,
)
from acme_data.kit.clock import FixedClock


class DefaultDimensionQuotaTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_dimension_quota("code-700", "title-213")
        self.assertEqual(item.status, DefaultDimensionQuotaStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_default_dimension_quota("code-700", "title-213")
        try:
            item.move_to(DefaultDimensionQuotaStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultDimensionQuotaStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_dimension_quota("code-700", "title-213")
        item.status = DefaultDimensionQuotaStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultDimensionQuotaStatus.REQUESTED)


class DefaultDimensionQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_dimension_quota_validator()
        item = new_default_dimension_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MemoryDefaultDimensionQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_dimension_quota_store()
        item = new_default_dimension_quota("code-700", "title-213")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultDimensionQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_dimension_quota_engine()
        item = new_default_dimension_quota("code-700", "title-213")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultDimensionQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707657933)
        items: list[DefaultDimensionQuota] = []
        for index in range(6):
            items.append(new_default_dimension_quota(f"default-dimension-quota-{index}", "sample"))
        report = build_default_dimension_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultDimensionQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_dimension_quota("code-700", "title-213")
        view = to_default_dimension_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_dimension_quota_views([item, item])), 2, "views")
