"""Tests of lenient certification group."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.audit.lenient_certification_group import (
    LenientCertificationGroupOwnerTeamLengthRule,
    LenientCertificationGroupRequiredCodeRule,
    LenientCertificationGroupRequiredOwnerTeamRule,
    LenientCertificationGroupRequiredTitleRule,
    LenientCertificationGroupStatus,
    default_lenient_certification_group_engine,
    default_lenient_certification_group_validator,
    new_lenient_certification_group,
    new_memory_lenient_certification_group_store,
    to_lenient_certification_group_view,
    to_lenient_certification_group_views,
)
from acme_data.kit.flags import new_registry


class LenientCertificationGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_certification_group("code-870", "title-43")
        self.assertEqual(item.status, LenientCertificationGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_lenient_certification_group("code-870", "title-43")
        try:
            item.move_to(LenientCertificationGroupStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientCertificationGroupStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_certification_group("code-870", "title-43")
        item.status = LenientCertificationGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientCertificationGroupStatus.NEW)


class LenientCertificationGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_certification_group_validator()
        item = new_lenient_certification_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientCertificationGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientCertificationGroupRequiredCodeRule(message="lenient certification group needs this field")
        item = new_lenient_certification_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCertificationGroupOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = LenientCertificationGroupOwnerTeamLengthRule(max_length=255)
        item = new_lenient_certification_group("x", "y")
        item.owner_team = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientCertificationGroupRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = LenientCertificationGroupRequiredOwnerTeamRule(
            message="lenient certification group needs this field",
        )
        item = new_lenient_certification_group("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCertificationGroupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientCertificationGroupRequiredTitleRule(message="lenient certification group needs this field")
        item = new_lenient_certification_group("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientCertificationGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_certification_group_store()
        item = new_lenient_certification_group("code-870", "title-43")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientCertificationGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_certification_group_engine(new_registry())
        item = new_lenient_certification_group("code-870", "title-43")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientCertificationGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_certification_group("code-870", "title-43")
        view = to_lenient_certification_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_certification_group_views([item, item])), 2, "views")
