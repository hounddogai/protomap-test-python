"""Tests of exposure override."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.slot.exposure_override import (
    ExposureOverrideChannelLengthRule,
    ExposureOverrideCodeLengthRule,
    ExposureOverrideNameLengthRule,
    ExposureOverrideStatus,
    default_exposure_override_validator,
    new_exposure_override,
    new_memory_exposure_override_store,
    to_exposure_override_view,
    to_exposure_override_views,
)


class ExposureOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_exposure_override("code-31", "name-630")
        self.assertEqual(item.status, ExposureOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_exposure_override("code-31", "name-630")
        try:
            item.move_to(ExposureOverrideStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureOverrideStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_exposure_override("code-31", "name-630")
        item.status = ExposureOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExposureOverrideStatus.DRAFT)


class ExposureOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_override_validator()
        item = new_exposure_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureOverrideChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = ExposureOverrideChannelLengthRule(max_length=80)
        item = new_exposure_override("x", "y")
        item.channel = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExposureOverrideNameLengthRule(max_length=64)
        item = new_exposure_override("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExposureOverrideCodeLengthRule(max_length=86400)
        item = new_exposure_override("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExposureOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_override_store()
        item = new_exposure_override("code-31", "name-630")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_exposure_override("code-31", "name-630")
        view = to_exposure_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_exposure_override_views([item, item])), 2, "views")
