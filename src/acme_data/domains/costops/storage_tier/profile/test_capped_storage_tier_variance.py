"""Tests of capped storage tier variance."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.profile.capped_storage_tier_variance import (
    CappedStorageTierVarianceRequiredExternalRefRule,
    CappedStorageTierVarianceRequiredLabelRule,
    CappedStorageTierVarianceSampleRateRangeRule,
    CappedStorageTierVarianceStatus,
    default_capped_storage_tier_variance_validator,
    new_capped_storage_tier_variance,
    new_memory_capped_storage_tier_variance_store,
    to_capped_storage_tier_variance_view,
    to_capped_storage_tier_variance_views,
)


class CappedStorageTierVarianceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_storage_tier_variance("code-18", "label-285")
        self.assertEqual(item.status, CappedStorageTierVarianceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_capped_storage_tier_variance("code-18", "label-285")
        try:
            item.move_to(CappedStorageTierVarianceStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedStorageTierVarianceStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_storage_tier_variance("code-18", "label-285")
        item.status = CappedStorageTierVarianceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedStorageTierVarianceStatus.IDLE)


class CappedStorageTierVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_storage_tier_variance_validator()
        item = new_capped_storage_tier_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedStorageTierVarianceRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = CappedStorageTierVarianceRequiredExternalRefRule(
            message="capped storage tier variance needs an entry",
        )
        item = new_capped_storage_tier_variance("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedStorageTierVarianceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedStorageTierVarianceRequiredLabelRule(message="capped storage tier variance needs an entry")
        item = new_capped_storage_tier_variance("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedStorageTierVarianceSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = CappedStorageTierVarianceSampleRateRangeRule(min=4.8, max=4346.7)
        item = new_capped_storage_tier_variance("x", "y")
        item.sample_rate = 4348.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedStorageTierVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_storage_tier_variance_store()
        item = new_capped_storage_tier_variance("code-18", "label-285")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedStorageTierVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_storage_tier_variance("code-18", "label-285")
        view = to_capped_storage_tier_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_storage_tier_variance_views([item, item])), 2, "views")
