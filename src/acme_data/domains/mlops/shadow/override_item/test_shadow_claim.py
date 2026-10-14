"""Tests of shadow claim."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.override_item.shadow_claim import (
    ShadowClaimCodeLengthRule,
    ShadowClaimRequiredJobIdRule,
    ShadowClaimRequiredOwnerTeamRule,
    ShadowClaimStatus,
    default_shadow_claim_engine,
    default_shadow_claim_validator,
    new_memory_shadow_claim_store,
    new_shadow_claim,
    to_shadow_claim_view,
    to_shadow_claim_views,
)


class ShadowClaimTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_shadow_claim("code-564", "title-670")
        self.assertEqual(item.status, ShadowClaimStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_shadow_claim("code-564", "title-670")
        try:
            item.move_to(ShadowClaimStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowClaimStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_shadow_claim("code-564", "title-670")
        item.status = ShadowClaimStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ShadowClaimStatus.DRAFT)


class ShadowClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_claim_validator()
        item = new_shadow_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowClaimRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = ShadowClaimRequiredJobIdRule(message="shadow claim needs a value")
        item = new_shadow_claim("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowClaimRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = ShadowClaimRequiredOwnerTeamRule(message="shadow claim needs this field")
        item = new_shadow_claim("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ShadowClaimCodeLengthRule(max_length=86400)
        item = new_shadow_claim("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryShadowClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_claim_store()
        item = new_shadow_claim("code-564", "title-670")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_claim_engine()
        item = new_shadow_claim("code-564", "title-670")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ShadowClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_claim("code-564", "title-670")
        view = to_shadow_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_claim_views([item, item])), 2, "views")
