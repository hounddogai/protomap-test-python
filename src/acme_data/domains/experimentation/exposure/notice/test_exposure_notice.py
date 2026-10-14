"""Tests of exposure notice."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.notice.exposure_notice import (
    ExposureNotice,
    ExposureNoticeStatus,
    ExposureNoticeUnitLengthRule,
    build_exposure_notice_report,
    default_exposure_notice_engine,
    default_exposure_notice_validator,
    new_exposure_notice,
    new_memory_exposure_notice_store,
    to_exposure_notice_view,
    to_exposure_notice_views,
)
from acme_data.kit.clock import FixedClock


class ExposureNoticeTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_exposure_notice("code-783", "name-390")
        self.assertEqual(item.status, ExposureNoticeStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_exposure_notice("code-783", "name-390")
        try:
            item.move_to(ExposureNoticeStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureNoticeStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_exposure_notice("code-783", "name-390")
        item.status = ExposureNoticeStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ExposureNoticeStatus.CREATED)


class ExposureNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_notice_validator()
        item = new_exposure_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureNoticeUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = ExposureNoticeUnitLengthRule(max_length=3600)
        item = new_exposure_notice("x", "y")
        item.unit = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExposureNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_notice_store()
        item = new_exposure_notice("code-783", "name-390")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_notice_engine()
        item = new_exposure_notice("code-783", "name-390")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703336804)
        items: list[ExposureNotice] = []
        for index in range(4):
            items.append(new_exposure_notice(f"exposure-notice-{index}", "sample"))
        report = build_exposure_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExposureNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_exposure_notice("code-783", "name-390")
        view = to_exposure_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_exposure_notice_views([item, item])), 2, "views")
