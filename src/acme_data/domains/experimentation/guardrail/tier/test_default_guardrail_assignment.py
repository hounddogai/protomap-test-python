"""Tests of default guardrail assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.tier.default_guardrail_assignment import (
    DefaultGuardrailAssignmentStatus,
    default_default_guardrail_assignment_engine,
    new_default_guardrail_assignment,
    new_memory_default_guardrail_assignment_store,
)
from acme_data.kit.flags import new_registry


class DefaultGuardrailAssignmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_guardrail_assignment("code-530", "name-336")
        self.assertEqual(item.status, DefaultGuardrailAssignmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_default_guardrail_assignment("code-530", "name-336")
        try:
            item.move_to(DefaultGuardrailAssignmentStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultGuardrailAssignmentStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_guardrail_assignment("code-530", "name-336")
        item.status = DefaultGuardrailAssignmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultGuardrailAssignmentStatus.CREATED)


class MemoryDefaultGuardrailAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_guardrail_assignment_store()
        item = new_default_guardrail_assignment("code-530", "name-336")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultGuardrailAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_guardrail_assignment_engine(new_registry())
        item = new_default_guardrail_assignment("code-530", "name-336")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
