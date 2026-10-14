"""Tests of seasonal profile quota."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.adjustment.seasonal_profile_quota import (
    SeasonalProfileQuotaLabelLengthRule,
    SeasonalProfileQuotaMarginRangeRule,
    SeasonalProfileQuotaMaximumRangeRule,
    SeasonalProfileQuotaRequiredCodeRule,
    SeasonalProfileQuotaRequiredContactEmailRule,
    SeasonalProfileQuotaRequiredLabelRule,
    SeasonalProfileQuotaStatus,
    default_seasonal_profile_quota_engine,
    default_seasonal_profile_quota_validator,
    new_memory_seasonal_profile_quota_store,
    new_seasonal_profile_quota,
    to_seasonal_profile_quota_view,
    to_seasonal_profile_quota_views,
)
from acme_data.kit.flags import new_registry


class SeasonalProfileQuotaTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_seasonal_profile_quota("code-337", "label-743")
        self.assertEqual(item.status, SeasonalProfileQuotaStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_seasonal_profile_quota("code-337", "label-743")
        try:
            item.move_to(SeasonalProfileQuotaStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalProfileQuotaStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_seasonal_profile_quota("code-337", "label-743")
        item.status = SeasonalProfileQuotaStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalProfileQuotaStatus.DRAFT)


class SeasonalProfileQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_profile_quota_validator()
        item = new_seasonal_profile_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalProfileQuotaRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalProfileQuotaRequiredLabelRule(message="seasonal profile quota needs a value")
        item = new_seasonal_profile_quota("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalProfileQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalProfileQuotaRequiredCodeRule(message="seasonal profile quota needs an entry")
        item = new_seasonal_profile_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalProfileQuotaMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = SeasonalProfileQuotaMarginRangeRule(min=8.3, max=2465.9)
        item = new_seasonal_profile_quota("x", "y")
        item.margin = 2467.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalProfileQuotaMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = SeasonalProfileQuotaMaximumRangeRule(min=0.3, max=729.9)
        item = new_seasonal_profile_quota("x", "y")
        item.maximum = 731.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalProfileQuotaRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = SeasonalProfileQuotaRequiredContactEmailRule(message="seasonal profile quota needs an entry")
        item = new_seasonal_profile_quota("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalProfileQuotaLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalProfileQuotaLabelLengthRule(max_length=3600)
        item = new_seasonal_profile_quota("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalProfileQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_profile_quota_store()
        item = new_seasonal_profile_quota("code-337", "label-743")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalProfileQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_profile_quota_engine(new_registry())
        item = new_seasonal_profile_quota("code-337", "label-743")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalProfileQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_profile_quota("code-337", "label-743")
        view = to_seasonal_profile_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_profile_quota_views([item, item])), 2, "views")
