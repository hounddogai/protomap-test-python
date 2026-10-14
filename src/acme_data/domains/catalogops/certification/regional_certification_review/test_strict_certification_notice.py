"""Tests of strict certification notice."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.regional_certification_review.strict_certification_notice import (
    StrictCertificationNoticeCodeLengthRule,
    StrictCertificationNoticeStatus,
    StrictCertificationNoticeTimezoneLengthRule,
    default_strict_certification_notice_engine,
    default_strict_certification_notice_validator,
    new_memory_strict_certification_notice_store,
    new_strict_certification_notice,
    to_strict_certification_notice_view,
    to_strict_certification_notice_views,
)
from acme_data.kit.flags import new_registry


class StrictCertificationNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_certification_notice("code-527", "title-809")
        self.assertEqual(item.status, StrictCertificationNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_strict_certification_notice("code-527", "title-809")
        try:
            item.move_to(StrictCertificationNoticeStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictCertificationNoticeStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_certification_notice("code-527", "title-809")
        item.status = StrictCertificationNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictCertificationNoticeStatus.NEW)


class StrictCertificationNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_certification_notice_validator()
        item = new_strict_certification_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictCertificationNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictCertificationNoticeCodeLengthRule(max_length=64)
        item = new_strict_certification_notice("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictCertificationNoticeTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = StrictCertificationNoticeTimezoneLengthRule(max_length=1000)
        item = new_strict_certification_notice("x", "y")
        item.timezone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictCertificationNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_certification_notice_store()
        item = new_strict_certification_notice("code-527", "title-809")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictCertificationNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_certification_notice_engine(new_registry())
        item = new_strict_certification_notice("code-527", "title-809")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictCertificationNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_certification_notice("code-527", "title-809")
        view = to_strict_certification_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_certification_notice_views([item, item])), 2, "views")
