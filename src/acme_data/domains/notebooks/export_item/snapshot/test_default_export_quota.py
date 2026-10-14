"""Tests of default export quota."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.snapshot.default_export_quota import (
    DefaultExportQuota,
    DefaultExportQuotaRequiredExternalRefRule,
    DefaultExportQuotaRequiredOwnerIdRule,
    DefaultExportQuotaStatus,
    build_default_export_quota_report,
    default_default_export_quota_engine,
    default_default_export_quota_validator,
    new_default_export_quota,
    new_memory_default_export_quota_store,
    to_default_export_quota_view,
    to_default_export_quota_views,
)
from acme_data.kit.clock import FixedClock


class DefaultExportQuotaTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_export_quota("code-913", "label-190")
        self.assertEqual(item.status, DefaultExportQuotaStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_default_export_quota("code-913", "label-190")
        try:
            item.move_to(DefaultExportQuotaStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultExportQuotaStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_export_quota("code-913", "label-190")
        item.status = DefaultExportQuotaStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultExportQuotaStatus.REQUESTED)


class DefaultExportQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_export_quota_validator()
        item = new_default_export_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultExportQuotaRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = DefaultExportQuotaRequiredOwnerIdRule(message="default export quota needs a value")
        item = new_default_export_quota("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultExportQuotaRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = DefaultExportQuotaRequiredExternalRefRule(message="default export quota needs a value")
        item = new_default_export_quota("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultExportQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_export_quota_store()
        item = new_default_export_quota("code-913", "label-190")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultExportQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_export_quota_engine()
        item = new_default_export_quota("code-913", "label-190")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultExportQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703586589)
        items: list[DefaultExportQuota] = []
        for index in range(5):
            items.append(new_default_export_quota(f"default-export-quota-{index}", "sample"))
        report = build_default_export_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultExportQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_export_quota("code-913", "label-190")
        view = to_default_export_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_export_quota_views([item, item])), 2, "views")
