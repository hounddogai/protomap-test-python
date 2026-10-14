"""Fallback purpose policies: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.manifests.access_request_manifest import (
    AccessRequestManifest,
    normalize_access_request_manifest_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class FallbackPurposePolicyStatus(StrEnum):
    """Where a fallback purpose policy is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackPurposePolicy:
    """One fallback purpose policy, with what the planners need to act on it."""

    code: str
    title: str
    model_id: str
    row_count: int
    weight: float
    external_ref: str
    status: FallbackPurposePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackPurposePolicyStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackPurposePolicyStatus) -> bool:
        match self.status:
            case FallbackPurposePolicyStatus.CREATED:
                match next_:
                    case FallbackPurposePolicyStatus.VALIDATED:
                        return True
                return False
            case FallbackPurposePolicyStatus.VALIDATED:
                return next_ == FallbackPurposePolicyStatus.PUBLISHED
            case FallbackPurposePolicyStatus.PUBLISHED:
                match next_:
                    case FallbackPurposePolicyStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackPurposePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback purpose policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(float(self.row_count) * self.weight, 2)

    def copy(self) -> FallbackPurposePolicy:
        return FallbackPurposePolicy(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            row_count=self.row_count,
            weight=self.weight,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_purpose_policy(code: str, title: str) -> FallbackPurposePolicy:
    """Starts a fallback purpose policy in status created."""
    return FallbackPurposePolicy(
        code=code,
        title=title,
        model_id="",
        row_count=0,
        weight=0.0,
        external_ref="",
        status=FallbackPurposePolicyStatus.CREATED,
    )


class FallbackPurposePolicyRule(Protocol):
    """A rule a fallback purpose policy must pass. Check returns its problems, or none."""

    def check(self, item: FallbackPurposePolicy) -> list[str]: ...


@dataclass
class FallbackPurposePolicyRequiredTitleRule:
    message: str

    def check(self, item: FallbackPurposePolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackPurposePolicyRowCountRangeRule:
    min: int
    max: int

    def check(self, item: FallbackPurposePolicy) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class FallbackPurposePolicyModelIdLengthRule:
    max_length: int

    def check(self, item: FallbackPurposePolicy) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackPurposePolicyValidator:
    """Runs every rule of a fallback purpose policy."""

    rules: list[FallbackPurposePolicyRule]

    def validate(self, item: FallbackPurposePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackPurposePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackPurposePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_purpose_policy_validator() -> FallbackPurposePolicyValidator:
    return FallbackPurposePolicyValidator(
        rules=[FallbackPurposePolicyRequiredTitleRule(message="fallback purpose policy needs an entry"), FallbackPurposePolicyRowCountRangeRule(min=32, max=86400), FallbackPurposePolicyModelIdLengthRule(max_length=80)],
    )


class FallbackPurposePolicyStore(Protocol):
    """Keeps fallback purpose policies by code."""

    def find(self, code: str) -> FallbackPurposePolicy | None: ...

    def save(self, item: FallbackPurposePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackPurposePolicy]: ...


@dataclass
class MemoryFallbackPurposePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackPurposePolicy]
    order: list[str]

    def find(self, code: str) -> FallbackPurposePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackPurposePolicy) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[FallbackPurposePolicy]:
        out: list[FallbackPurposePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_purpose_policy_store() -> FallbackPurposePolicyStore:
    return MemoryFallbackPurposePolicyStore(items={}, order=[])


@dataclass
class CachedFallbackPurposePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackPurposePolicyStore
    entries: dict[str, FallbackPurposePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackPurposePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackPurposePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackPurposePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackPurposePolicy]:
        return self.inner.list()


def new_cached_fallback_purpose_policy_store(
    inner: MemoryFallbackPurposePolicyStore,
    ttl: int,
    clock: Clock,
) -> FallbackPurposePolicyStore:
    return CachedFallbackPurposePolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackPurposePolicyQuery:
    """Selects fallback purpose policies. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackPurposePolicy) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackPurposePolicy]) -> list[FallbackPurposePolicy]:
        matched: list[FallbackPurposePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_purpose_policies(
    store: FallbackPurposePolicyStore,
    query: FallbackPurposePolicyQuery,
) -> list[FallbackPurposePolicy]:
    return query.apply(store.list())


class FallbackPurposePolicyModifier(Protocol):
    """One step of the fallback purpose policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackPurposePolicy, value: float) -> float: ...


@dataclass
class MinimumFallbackPurposePolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackPurposePolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleFallbackPurposePolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FallbackPurposePolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackPurposePolicyRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: FallbackPurposePolicy, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class FallbackPurposePolicyEngine:
    """Runs the fallback purpose policy steps in order and keeps a trace of each."""

    steps: list[FallbackPurposePolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackPurposePolicy) -> float:
        current = item.adjusted_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackPurposePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_purpose_policy_engine() -> FallbackPurposePolicyEngine:
    return FallbackPurposePolicyEngine(
        steps=[MinimumFallbackPurposePolicyAdjuster(minimum=48.4), TitleFallbackPurposePolicyAdjuster(factors={"retail": 0.9, "north": 1.25}), FallbackPurposePolicyRowCountOffsetAdjuster(weight=1.13)],
        trace=[],
        floor=3.0,
        ceiling=14438.5,
    )


@dataclass
class FallbackPurposePolicyView:
    """How screens and exports show a fallback purpose policy."""

    code: str
    title: str
    model_id_text: str
    row_count: str
    weight_text: str
    external_ref_text: str
    status_label: str


def to_fallback_purpose_policy_view(item: FallbackPurposePolicy) -> FallbackPurposePolicyView:
    return FallbackPurposePolicyView(
        code=item.code,
        title=truncate(item.title, 64),
        model_id_text=item.model_id,
        row_count=str(item.row_count),
        weight_text=format(item.weight, ".2f"),
        external_ref_text=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_purpose_policy_views(items: list[FallbackPurposePolicy]) -> list[FallbackPurposePolicyView]:
    views: list[FallbackPurposePolicyView] = []
    for item in items:
        views.append(to_fallback_purpose_policy_view(item))
    return views


def sum_fallback_purpose_policy_view(view: FallbackPurposePolicyView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_weight = float(view.weight_text)
    return float(parsed_row_count) + parsed_weight


@dataclass
class FallbackPurposePolicyWorkflow:
    """Moves fallback purpose policies through their life cycle and keeps a journal of what it did."""

    store: FallbackPurposePolicyStore
    validator: FallbackPurposePolicyValidator
    clock: Clock
    journal: list[str]
    engine: FallbackPurposePolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback purpose policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackPurposePolicyStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback purpose policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackPurposePolicyStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback purpose policy {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_purpose_policy_workflow(
    store: FallbackPurposePolicyStore,
    clock: Clock,
) -> FallbackPurposePolicyWorkflow:
    return FallbackPurposePolicyWorkflow(
        store=store,
        validator=default_fallback_purpose_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_purpose_policy_engine(),
    )


def fallback_purpose_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def fallback_purpose_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68809.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68809.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_purpose_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_access_request_manifests_for_policy(items: list[AccessRequestManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_fallback_purpose_policies_from_manifest(
    items: list[AccessRequestManifest],
) -> list[FallbackPurposePolicy]:
    out: list[FallbackPurposePolicy] = []
    for item in items:
        derived = new_fallback_purpose_policy(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_fallback_purpose_policy(item: FallbackPurposePolicy) -> str:
    return normalize_access_request_manifest_code(item.code)
