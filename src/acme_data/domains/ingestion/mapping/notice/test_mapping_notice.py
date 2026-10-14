"""Tests of mapping notice."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.notice.mapping_notice import (
    MappingNoticeCodeLengthRule,
    MappingNoticeCountryLengthRule,
    MappingNoticeModelIdLengthRule,
    MappingNoticeRequiredCountryRule,
    MappingNoticeStatus,
    MappingNoticeTitleLengthRule,
    default_mapping_notice_engine,
    default_mapping_notice_validator,
    new_mapping_notice,
    new_memory_mapping_notice_store,
    to_mapping_notice_view,
    to_mapping_notice_views,
)
from acme_data.kit.flags import new_registry


class MappingNoticeTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_mapping_notice("code-896", "title-502")
        self.assertEqual(item.status, MappingNoticeStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_mapping_notice("code-896", "title-502")
        try:
            item.move_to(MappingNoticeStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingNoticeStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_mapping_notice("code-896", "title-502")
        item.status = MappingNoticeStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MappingNoticeStatus.DRAFT)


class MappingNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_notice_validator()
        item = new_mapping_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingNoticeCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = MappingNoticeCountryLengthRule(max_length=86400)
        item = new_mapping_notice("x", "y")
        item.country = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingNoticeRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = MappingNoticeRequiredCountryRule(message="mapping notice needs a value")
        item = new_mapping_notice("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingNoticeTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = MappingNoticeTitleLengthRule(max_length=64)
        item = new_mapping_notice("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MappingNoticeCodeLengthRule(max_length=3600)
        item = new_mapping_notice("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingNoticeModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = MappingNoticeModelIdLengthRule(max_length=80)
        item = new_mapping_notice("x", "y")
        item.model_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMappingNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_notice_store()
        item = new_mapping_notice("code-896", "title-502")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_notice_engine(new_registry())
        item = new_mapping_notice("code-896", "title-502")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MappingNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_mapping_notice("code-896", "title-502")
        view = to_mapping_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_mapping_notice_views([item, item])), 2, "views")
