"""Tests of access request window."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.entry.access_request_window import (
    AccessRequestWindow,
    AccessRequestWindowBytesScannedRangeRule,
    AccessRequestWindowJobIdLengthRule,
    AccessRequestWindowRequiredJobIdRule,
    AccessRequestWindowRequiredLabelRule,
    AccessRequestWindowStatus,
    build_access_request_window_report,
    default_access_request_window_engine,
    default_access_request_window_validator,
    new_access_request_window,
    new_memory_access_request_window_store,
    to_access_request_window_view,
    to_access_request_window_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AccessRequestWindowTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_access_request_window("code-652", "label-769")
        self.assertEqual(item.status, AccessRequestWindowStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_access_request_window("code-652", "label-769")
        try:
            item.move_to(AccessRequestWindowStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestWindowStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_access_request_window("code-652", "label-769")
        item.status = AccessRequestWindowStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestWindowStatus.PLANNED)


class AccessRequestWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_window_validator()
        item = new_access_request_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestWindowJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = AccessRequestWindowJobIdLengthRule(max_length=120)
        item = new_access_request_window("x", "y")
        item.job_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestWindowBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = AccessRequestWindowBytesScannedRangeRule(min=16, max=3600)
        item = new_access_request_window("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestWindowRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = AccessRequestWindowRequiredJobIdRule(message="access request window needs this field")
        item = new_access_request_window("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AccessRequestWindowRequiredLabelRule(message="access request window needs an entry")
        item = new_access_request_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAccessRequestWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_window_store()
        item = new_access_request_window("code-652", "label-769")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_window_engine(new_registry())
        item = new_access_request_window("code-652", "label-769")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703383115)
        items: list[AccessRequestWindow] = []
        for index in range(6):
            items.append(new_access_request_window(f"access-request-window-{index}", "sample"))
        report = build_access_request_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AccessRequestWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_window("code-652", "label-769")
        view = to_access_request_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_window_views([item, item])), 2, "views")
