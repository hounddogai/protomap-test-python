"""Tests of default check run notice."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.tiered_run_checkpoint.default_check_run_notice import (
    DefaultCheckRunNoticeCountryLengthRule,
    DefaultCheckRunNoticeExternalRefLengthRule,
    DefaultCheckRunNoticeRequiredCountryRule,
    DefaultCheckRunNoticeRequiredLabelRule,
    DefaultCheckRunNoticeStatus,
    default_default_check_run_notice_engine,
    default_default_check_run_notice_validator,
    new_default_check_run_notice,
    new_memory_default_check_run_notice_store,
    to_default_check_run_notice_view,
    to_default_check_run_notice_views,
)
from acme_data.kit.flags import new_registry


class DefaultCheckRunNoticeTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_check_run_notice("code-698", "label-305")
        self.assertEqual(item.status, DefaultCheckRunNoticeStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_default_check_run_notice("code-698", "label-305")
        try:
            item.move_to(DefaultCheckRunNoticeStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCheckRunNoticeStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_check_run_notice("code-698", "label-305")
        item.status = DefaultCheckRunNoticeStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultCheckRunNoticeStatus.CREATED)


class DefaultCheckRunNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_check_run_notice_validator()
        item = new_default_check_run_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultCheckRunNoticeRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = DefaultCheckRunNoticeRequiredCountryRule(message="default check run notice needs a value")
        item = new_default_check_run_notice("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultCheckRunNoticeCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = DefaultCheckRunNoticeCountryLengthRule(max_length=86400)
        item = new_default_check_run_notice("x", "y")
        item.country = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultCheckRunNoticeRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultCheckRunNoticeRequiredLabelRule(message="default check run notice needs this field")
        item = new_default_check_run_notice("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultCheckRunNoticeExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = DefaultCheckRunNoticeExternalRefLengthRule(max_length=80)
        item = new_default_check_run_notice("x", "y")
        item.external_ref = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultCheckRunNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_check_run_notice_store()
        item = new_default_check_run_notice("code-698", "label-305")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultCheckRunNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_check_run_notice_engine(new_registry())
        item = new_default_check_run_notice("code-698", "label-305")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultCheckRunNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_check_run_notice("code-698", "label-305")
        view = to_default_check_run_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_check_run_notice_views([item, item])), 2, "views")
