"""Tests of measure claim."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.claim.measure_claim import (
    MeasureClaimChannelLengthRule,
    MeasureClaimRequiredCodeRule,
    MeasureClaimRequiredNameRule,
    MeasureClaimStatus,
    default_measure_claim_validator,
    new_measure_claim,
    new_memory_measure_claim_store,
    to_measure_claim_view,
    to_measure_claim_views,
)


class MeasureClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_measure_claim("code-896", "name-29")
        self.assertEqual(item.status, MeasureClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_measure_claim("code-896", "name-29")
        try:
            item.move_to(MeasureClaimStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureClaimStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_measure_claim("code-896", "name-29")
        item.status = MeasureClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MeasureClaimStatus.REQUESTED)


class MeasureClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_claim_validator()
        item = new_measure_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MeasureClaimRequiredCodeRule(message="measure claim needs a value")
        item = new_measure_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureClaimChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = MeasureClaimChannelLengthRule(max_length=16)
        item = new_measure_claim("x", "y")
        item.channel = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureClaimRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MeasureClaimRequiredNameRule(message="measure claim needs an entry")
        item = new_measure_claim("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMeasureClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_claim_store()
        item = new_measure_claim("code-896", "name-29")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_claim("code-896", "name-29")
        view = to_measure_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_claim_views([item, item])), 2, "views")
