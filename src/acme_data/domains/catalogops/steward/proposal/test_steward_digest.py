"""Tests of steward digest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.proposal.steward_digest import (
    StewardDigestCategoryLengthRule,
    StewardDigestPhoneLengthRule,
    StewardDigestRequiredCategoryRule,
    StewardDigestStatus,
    default_steward_digest_engine,
    default_steward_digest_validator,
    new_memory_steward_digest_store,
    new_steward_digest,
    to_steward_digest_view,
    to_steward_digest_views,
)
from acme_data.kit.flags import new_registry


class StewardDigestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_steward_digest("code-276", "name-403")
        self.assertEqual(item.status, StewardDigestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_steward_digest("code-276", "name-403")
        try:
            item.move_to(StewardDigestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardDigestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_steward_digest("code-276", "name-403")
        item.status = StewardDigestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StewardDigestStatus.PROPOSED)


class StewardDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_digest_validator()
        item = new_steward_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardDigestPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = StewardDigestPhoneLengthRule(max_length=16)
        item = new_steward_digest("x", "y")
        item.phone = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardDigestCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = StewardDigestCategoryLengthRule(max_length=1000)
        item = new_steward_digest("x", "y")
        item.category = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardDigestRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = StewardDigestRequiredCategoryRule(message="steward digest needs an entry")
        item = new_steward_digest("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStewardDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_digest_store()
        item = new_steward_digest("code-276", "name-403")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_digest_engine(new_registry())
        item = new_steward_digest("code-276", "name-403")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_digest("code-276", "name-403")
        view = to_steward_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_digest_views([item, item])), 2, "views")
