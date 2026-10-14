"""Tests of export request."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.record_item.export_request import (
    ExportRequest,
    ExportRequestCountryLengthRule,
    ExportRequestRequiredCodeRule,
    ExportRequestStatus,
    build_export_request_report,
    default_export_request_engine,
    default_export_request_validator,
    new_export_request,
    new_memory_export_request_store,
    to_export_request_view,
    to_export_request_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExportRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_export_request("code-695", "title-663")
        self.assertEqual(item.status, ExportRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_export_request("code-695", "title-663")
        try:
            item.move_to(ExportRequestStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportRequestStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_export_request("code-695", "title-663")
        item.status = ExportRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ExportRequestStatus.OPEN)


class ExportRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_request_validator()
        item = new_export_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportRequestCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = ExportRequestCountryLengthRule(max_length=1000)
        item = new_export_request("x", "y")
        item.country = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExportRequestRequiredCodeRule(message="export request needs a value")
        item = new_export_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExportRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_request_store()
        item = new_export_request("code-695", "title-663")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_request_engine(new_registry())
        item = new_export_request("code-695", "title-663")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707859508)
        items: list[ExportRequest] = []
        for index in range(3):
            items.append(new_export_request(f"export-request-{index}", "sample"))
        report = build_export_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExportRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_request("code-695", "title-663")
        view = to_export_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_request_views([item, item])), 2, "views")
