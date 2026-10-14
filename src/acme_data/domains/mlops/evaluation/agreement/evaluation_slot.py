"""Evaluation slots: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.manifests.legacy_deployment_entry import (
    LegacyDeploymentEntry,
    classify_legacy_deployment_entry,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class EvaluationSlotStatus(StrEnum):
    """Where a evaluation slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class EvaluationSlot:
    """A evaluation slot. Its code is unique within a tenant."""

    code: str
    name: str
    description: str
    grace_days: int
    retries: int
    segment: str
    region: str
    dataset_id: str
    timezone: str
    owner_id: str
    status: EvaluationSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: EvaluationSlotStatus) -> bool:
        match self.status:
            case EvaluationSlotStatus.PROPOSED:
                return next_ == EvaluationSlotStatus.APPROVED or next_ == EvaluationSlotStatus.REJECTED
            case EvaluationSlotStatus.APPROVED:
                return next_ == EvaluationSlotStatus.WITHDRAWN
            case EvaluationSlotStatus.REJECTED:
                return next_ == EvaluationSlotStatus.WITHDRAWN
        return False

    def move_to(self, next_: EvaluationSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'evaluation slot'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.retries) * float(self.grace_days), 2)

    def copy(self) -> EvaluationSlot:
        return EvaluationSlot(
            code=self.code,
            name=self.name,
            description=self.description,
            grace_days=self.grace_days,
            retries=self.retries,
            segment=self.segment,
            region=self.region,
            dataset_id=self.dataset_id,
            timezone=self.timezone,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_evaluation_slot(code: str, name: str) -> EvaluationSlot:
    """Starts a evaluation slot in status proposed."""
    return EvaluationSlot(
        code=code,
        name=name,
        description="",
        grace_days=0,
        retries=0,
        segment="",
        region="",
        dataset_id="",
        timezone="",
        owner_id="",
        status=EvaluationSlotStatus.PROPOSED,
    )


class EvaluationSlotRule(Protocol):
    """A rule a evaluation slot must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationSlot) -> list[str]: ...


@dataclass
class EvaluationSlotNameLengthRule:
    max_length: int

    def check(self, item: EvaluationSlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationSlotRetriesRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationSlot) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class EvaluationSlotCodeLengthRule:
    max_length: int

    def check(self, item: EvaluationSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationSlotRequiredNameRule:
    message: str

    def check(self, item: EvaluationSlot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationSlotValidator:
    """Runs every rule of a evaluation slot."""

    rules: list[EvaluationSlotRule]

    def validate(self, item: EvaluationSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_slot_validator() -> EvaluationSlotValidator:
    return EvaluationSlotValidator(
        rules=[EvaluationSlotNameLengthRule(max_length=1000), EvaluationSlotRetriesRangeRule(min=32, max=32), EvaluationSlotCodeLengthRule(max_length=255), EvaluationSlotRequiredNameRule(message="evaluation slot needs a value")],
    )


class EvaluationSlotStore(Protocol):
    """Keeps evaluation slots by code."""

    def find(self, code: str) -> EvaluationSlot | None: ...

    def save(self, item: EvaluationSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationSlot]: ...


@dataclass
class MemoryEvaluationSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationSlot]
    order: list[str]

    def find(self, code: str) -> EvaluationSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationSlot) -> None:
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

    def list(self) -> list[EvaluationSlot]:
        out: list[EvaluationSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_slot_store() -> EvaluationSlotStore:
    return MemoryEvaluationSlotStore(items={}, order=[])


@dataclass
class CachedEvaluationSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationSlotStore
    entries: dict[str, EvaluationSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationSlot]:
        return self.inner.list()


def new_cached_evaluation_slot_store(
    inner: MemoryEvaluationSlotStore,
    ttl: int,
    clock: Clock,
) -> EvaluationSlotStore:
    return CachedEvaluationSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationSlotQuery:
    """Selects evaluation slots. Empty fields match all."""

    segment: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationSlot) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationSlot]) -> list[EvaluationSlot]:
        matched: list[EvaluationSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_slots(store: EvaluationSlotStore, query: EvaluationSlotQuery) -> list[EvaluationSlot]:
    return query.apply(store.list())


@dataclass
class EvaluationSlotView:
    """How screens and exports show a evaluation slot."""

    code: str
    name: str
    description: str
    grace_days: str
    retries: str
    segment: str
    region: str
    dataset_id_text: str
    timezone_text: str
    owner_id: str
    status_label: str


def to_evaluation_slot_view(item: EvaluationSlot) -> EvaluationSlotView:
    return EvaluationSlotView(
        code=truncate(item.code, 80),
        name=item.name,
        description=item.description,
        grace_days=str(item.grace_days),
        retries=str(item.retries),
        segment=item.segment,
        region=item.region,
        dataset_id_text=item.dataset_id,
        timezone_text=item.timezone,
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_slot_views(items: list[EvaluationSlot]) -> list[EvaluationSlotView]:
    views: list[EvaluationSlotView] = []
    for item in items:
        views.append(to_evaluation_slot_view(item))
    return views


def sum_evaluation_slot_view(view: EvaluationSlotView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_retries = int(view.retries)
    return float(parsed_grace_days) + float(parsed_retries)


@dataclass
class EvaluationSlotReport:
    """Totals of evaluation slots by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_evaluation_slot_report(title: str, items: list[EvaluationSlot], clock: Clock) -> EvaluationSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return EvaluationSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class EvaluationSlotService:
    """Moves evaluation slots through their life cycle and keeps a journal of what it did."""

    store: EvaluationSlotStore
    validator: EvaluationSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationSlotStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationSlotStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_evaluation_slot_service(store: EvaluationSlotStore, clock: Clock) -> EvaluationSlotService:
    return EvaluationSlotService(
        store=store,
        validator=default_evaluation_slot_validator(),
        clock=clock,
        journal=[],
    )


def evaluation_slot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def evaluation_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85225.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85225.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_evaluation_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("evaluation-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_legacy_deployment_entries_for_slot(items: list[LegacyDeploymentEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_evaluation_slots_from_entry(items: list[LegacyDeploymentEntry]) -> list[EvaluationSlot]:
    out: list[EvaluationSlot] = []
    for item in items:
        derived = new_evaluation_slot(item.code + "-plan", item.label())
        out.append(derived)
    return out


def classify_evaluation_slot(item: EvaluationSlot) -> str:
    return classify_legacy_deployment_entry(item.projected_value())
