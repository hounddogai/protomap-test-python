"""Chargeback manifests: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.exception.chargeback_exception import classify_chargeback_exception
from acme_data.domains.costops.chargeback.exception.chargeback_metric import ChargebackMetric
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class ChargebackManifestStatus(StrEnum):
    """Where a chargeback manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ChargebackManifest:
    """A chargeback manifest. Its code is unique within a tenant."""

    code: str
    name: str
    archived: bool
    contact_email: str
    score: float
    status: ChargebackManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ChargebackManifestStatus) -> bool:
        match self.status:
            case ChargebackManifestStatus.REQUESTED:
                return next_ == ChargebackManifestStatus.GRANTED or next_ == ChargebackManifestStatus.EXPIRED
            case ChargebackManifestStatus.GRANTED:
                return next_ == ChargebackManifestStatus.REVOKED or next_ == ChargebackManifestStatus.EXPIRED
            case ChargebackManifestStatus.REVOKED:
                return next_ == ChargebackManifestStatus.EXPIRED
        return False

    def move_to(self, next_: ChargebackManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> ChargebackManifest:
        return ChargebackManifest(
            code=self.code,
            name=self.name,
            archived=self.archived,
            contact_email=self.contact_email,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_chargeback_manifest(code: str, name: str) -> ChargebackManifest:
    """Starts a chargeback manifest in status requested."""
    return ChargebackManifest(
        code=code,
        name=name,
        archived=False,
        contact_email="",
        score=0.0,
        status=ChargebackManifestStatus.REQUESTED,
    )


class ChargebackManifestRule(Protocol):
    """A rule a chargeback manifest must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackManifest) -> list[str]: ...


@dataclass
class ChargebackManifestContactEmailLengthRule:
    max_length: int

    def check(self, item: ChargebackManifest) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackManifestCodeLengthRule:
    max_length: int

    def check(self, item: ChargebackManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackManifestRequiredNameRule:
    message: str

    def check(self, item: ChargebackManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackManifestValidator:
    """Runs every rule of a chargeback manifest."""

    rules: list[ChargebackManifestRule]

    def validate(self, item: ChargebackManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ChargebackManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_manifest_validator() -> ChargebackManifestValidator:
    return ChargebackManifestValidator(
        rules=[ChargebackManifestContactEmailLengthRule(max_length=3600), ChargebackManifestCodeLengthRule(max_length=32), ChargebackManifestRequiredNameRule(message="chargeback manifest needs an entry")],
    )


class ChargebackManifestStore(Protocol):
    """Keeps chargeback manifests by code."""

    def find(self, code: str) -> ChargebackManifest | None: ...

    def save(self, item: ChargebackManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackManifest]: ...


@dataclass
class MemoryChargebackManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackManifest]
    order: list[str]

    def find(self, code: str) -> ChargebackManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackManifest) -> None:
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

    def list(self) -> list[ChargebackManifest]:
        out: list[ChargebackManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_manifest_store() -> ChargebackManifestStore:
    return MemoryChargebackManifestStore(items={}, order=[])


@dataclass
class CachedChargebackManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackManifestStore
    entries: dict[str, ChargebackManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackManifest]:
        return self.inner.list()


def new_cached_chargeback_manifest_store(
    inner: MemoryChargebackManifestStore,
    ttl: int,
    clock: Clock,
) -> ChargebackManifestStore:
    return CachedChargebackManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ChargebackManifestQuery:
    """Selects chargeback manifests. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackManifest]) -> list[ChargebackManifest]:
        matched: list[ChargebackManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_manifests(
    store: ChargebackManifestStore,
    query: ChargebackManifestQuery,
) -> list[ChargebackManifest]:
    return query.apply(store.list())


class ChargebackManifestAdjuster(Protocol):
    """One step of the chargeback manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackManifest, value: float) -> float: ...


@dataclass
class MinimumChargebackManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChargebackManifestScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: ChargebackManifest, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PercentChargebackManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChargebackManifestEngine:
    """Runs the chargeback manifest steps in order and keeps a trace of each."""

    steps: list[ChargebackManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ChargebackManifest) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ChargebackManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_chargeback_manifest_engine() -> ChargebackManifestEngine:
    return ChargebackManifestEngine(
        steps=[MinimumChargebackManifestAdjuster(minimum=27.1), ChargebackManifestScoreOffsetAdjuster(weight=1.56), PercentChargebackManifestAdjuster(percent=12.1)],
        trace=[],
        floor=3.5,
        ceiling=94497.5,
    )


@dataclass
class ChargebackManifestView:
    """How screens and exports show a chargeback manifest."""

    code: str
    name_text: str
    archived: str
    contact_email: str
    score: str
    status_label: str


def to_chargeback_manifest_view(item: ChargebackManifest) -> ChargebackManifestView:
    return ChargebackManifestView(
        code=truncate(item.code, 64),
        name_text=truncate(item.name, 40),
        archived=f"{item.archived}",
        contact_email=item.contact_email,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_manifest_views(items: list[ChargebackManifest]) -> list[ChargebackManifestView]:
    views: list[ChargebackManifestView] = []
    for item in items:
        views.append(to_chargeback_manifest_view(item))
    return views


def sum_chargeback_manifest_view(view: ChargebackManifestView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class ChargebackManifestCoordinator:
    """Moves chargeback manifests through their life cycle and keeps a journal of what it did."""

    store: ChargebackManifestStore
    validator: ChargebackManifestValidator
    clock: Clock
    journal: list[str]
    engine: ChargebackManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ChargebackManifestStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ChargebackManifestStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback manifest {code} not found")
        result = self.engine.price(item)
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


def new_chargeback_manifest_coordinator(
    store: ChargebackManifestStore,
    clock: Clock,
) -> ChargebackManifestCoordinator:
    return ChargebackManifestCoordinator(
        store=store,
        validator=default_chargeback_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_chargeback_manifest_engine(),
    )


def chargeback_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39862.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39862.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_chargeback_manifest(score: float) -> str:
    """Names the band a chargeback manifest score falls in."""
    if score < 58.4:
        return "low"
    if score < 66.5:
        return "elevated"
    if score < 81.7:
        return "medium"
    return "high"


def chargeback_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_chargeback_metrics_for_manifest(items: list[ChargebackMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_chargeback_manifests_from_metric(items: list[ChargebackMetric]) -> list[ChargebackManifest]:
    out: list[ChargebackManifest] = []
    for item in items:
        derived = new_chargeback_manifest(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def assign_chargeback_manifest(item: ChargebackManifest) -> str:
    return classify_chargeback_exception(item.measured_value())
