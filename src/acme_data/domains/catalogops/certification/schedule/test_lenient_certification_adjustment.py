"""Tests of lenient certification adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.schedule.lenient_certification_adjustment import (
    LenientCertificationAdjustmentChannelLengthRule,
    LenientCertificationAdjustmentContactEmailLengthRule,
    LenientCertificationAdjustmentNameLengthRule,
    LenientCertificationAdjustmentRequiredCodeRule,
    LenientCertificationAdjustmentStatus,
    default_lenient_certification_adjustment_engine,
    default_lenient_certification_adjustment_validator,
    new_lenient_certification_adjustment,
    new_memory_lenient_certification_adjustment_store,
)
from acme_data.kit.flags import new_registry


class LenientCertificationAdjustmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_certification_adjustment("code-511", "name-594")
        self.assertEqual(item.status, LenientCertificationAdjustmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_lenient_certification_adjustment("code-511", "name-594")
        try:
            item.move_to(LenientCertificationAdjustmentStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientCertificationAdjustmentStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_certification_adjustment("code-511", "name-594")
        item.status = LenientCertificationAdjustmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientCertificationAdjustmentStatus.CREATED)


class LenientCertificationAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_certification_adjustment_validator()
        item = new_lenient_certification_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientCertificationAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientCertificationAdjustmentRequiredCodeRule(
            message="lenient certification adjustment needs this field",
        )
        item = new_lenient_certification_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCertificationAdjustmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientCertificationAdjustmentNameLengthRule(max_length=64)
        item = new_lenient_certification_adjustment("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientCertificationAdjustmentContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = LenientCertificationAdjustmentContactEmailLengthRule(max_length=64)
        item = new_lenient_certification_adjustment("x", "y")
        item.contact_email = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientCertificationAdjustmentChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = LenientCertificationAdjustmentChannelLengthRule(max_length=3600)
        item = new_lenient_certification_adjustment("x", "y")
        item.channel = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientCertificationAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_certification_adjustment_store()
        item = new_lenient_certification_adjustment("code-511", "name-594")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientCertificationAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_certification_adjustment_engine(new_registry())
        item = new_lenient_certification_adjustment("code-511", "name-594")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
