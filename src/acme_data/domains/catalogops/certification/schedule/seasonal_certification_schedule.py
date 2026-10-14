"""Seasonal certification schedules: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.regional_steward_quota.capped_steward_agreement import (
    CappedStewardAgreement,
)
from acme_data.domains.catalogops.steward.regional_steward_quota.seasonal_steward_quota import (
    classify_seasonal_steward_quota,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class SeasonalCertificationScheduleStatus(StrEnum):
    """Where a seasonal certification schedule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalCertificationSchedule:
    """A seasonal certification schedule as the certification team keeps it."""

    code: str
    label: str
    archived: bool
    rate: float
    amount: float
    budget: float
    phone: str
    floor_value: float
    status: SeasonalCertificationScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCertificationScheduleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalCertificationScheduleStatus) -> bool:
        match self.status:
            case SeasonalCertificationScheduleStatus.NEW:
                match next_:
                    case SeasonalCertificationScheduleStatus.QUEUED | SeasonalCertificationScheduleStatus.RUNNING:
                        return True
                return False
            case SeasonalCertificationScheduleStatus.QUEUED:
                match next_:
                    case SeasonalCertificationScheduleStatus.RUNNING | SeasonalCertificationScheduleStatus.DONE:
                        return True
                return False
            case SeasonalCertificationScheduleStatus.RUNNING:
                return next_ == SeasonalCertificationScheduleStatus.DONE or next_ == SeasonalCertificationScheduleStatus.FAILED
            case SeasonalCertificationScheduleStatus.DONE:
                return next_ == SeasonalCertificationScheduleStatus.FAILED
        return False

    def move_to(self, next_: SeasonalCertificationScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal certification schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_total(self) -> float:
        return round(self.floor_value + self.budget, 2)

    def copy(self) -> SeasonalCertificationSchedule:
        return SeasonalCertificationSchedule(
            code=self.code,
            label=self.label,
            archived=self.archived,
            rate=self.rate,
            amount=self.amount,
            budget=self.budget,
            phone=self.phone,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_certification_schedule(code: str, label: str) -> SeasonalCertificationSchedule:
    """Starts a seasonal certification schedule in status new."""
    return SeasonalCertificationSchedule(
        code=code,
        label=label,
        archived=False,
        rate=0.0,
        amount=0.0,
        budget=0.0,
        phone="",
        floor_value=0.0,
        status=SeasonalCertificationScheduleStatus.NEW,
    )


class SeasonalCertificationScheduleRule(Protocol):
    """A rule a seasonal certification schedule must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalCertificationSchedule) -> list[str]: ...


@dataclass
class SeasonalCertificationScheduleCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalCertificationSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCertificationScheduleBudgetRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalCertificationSchedule) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalCertificationScheduleCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalCertificationSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalCertificationScheduleRequiredLabelRule:
    message: str

    def check(self, item: SeasonalCertificationSchedule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCertificationScheduleAmountRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalCertificationSchedule) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class SeasonalCertificationScheduleValidator:
    """Runs every rule of a seasonal certification schedule."""

    rules: list[SeasonalCertificationScheduleRule]

    def validate(self, item: SeasonalCertificationSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalCertificationSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalCertificationSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_certification_schedule_validator() -> SeasonalCertificationScheduleValidator:
    return SeasonalCertificationScheduleValidator(
        rules=[SeasonalCertificationScheduleCodeLengthRule(max_length=1000), SeasonalCertificationScheduleBudgetRangeRule(min=7.4, max=347.0), SeasonalCertificationScheduleCodePrefixRule(prefix="REF"), SeasonalCertificationScheduleRequiredLabelRule(message="seasonal certification schedule needs an entry"), SeasonalCertificationScheduleAmountRangeRule(min=4.6, max=4582.5)],
    )


class SeasonalCertificationScheduleStore(Protocol):
    """Keeps seasonal certification schedules by code."""

    def find(self, code: str) -> SeasonalCertificationSchedule | None: ...

    def save(self, item: SeasonalCertificationSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalCertificationSchedule]: ...


@dataclass
class MemorySeasonalCertificationScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalCertificationSchedule]
    order: list[str]

    def find(self, code: str) -> SeasonalCertificationSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalCertificationSchedule) -> None:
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

    def list(self) -> list[SeasonalCertificationSchedule]:
        out: list[SeasonalCertificationSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_certification_schedule_store() -> SeasonalCertificationScheduleStore:
    return MemorySeasonalCertificationScheduleStore(items={}, order=[])


@dataclass
class CachedSeasonalCertificationScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalCertificationScheduleStore
    entries: dict[str, SeasonalCertificationSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalCertificationSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalCertificationSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalCertificationSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalCertificationSchedule]:
        return self.inner.list()


def new_cached_seasonal_certification_schedule_store(
    inner: MemorySeasonalCertificationScheduleStore,
    ttl: int,
    clock: Clock,
) -> SeasonalCertificationScheduleStore:
    return CachedSeasonalCertificationScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalCertificationScheduleQuery:
    """Selects seasonal certification schedules. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalCertificationSchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalCertificationSchedule]) -> list[SeasonalCertificationSchedule]:
        matched: list[SeasonalCertificationSchedule] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_certification_schedules(
    store: SeasonalCertificationScheduleStore,
    query: SeasonalCertificationScheduleQuery,
) -> list[SeasonalCertificationSchedule]:
    return query.apply(store.list())


@dataclass
class SeasonalCertificationScheduleView:
    """How screens and exports show a seasonal certification schedule."""

    code: str
    label_text: str
    archived: str
    rate_text: str
    amount: str
    budget_text: str
    phone: str
    floor_value_text: str
    status_label: str


def to_seasonal_certification_schedule_view(
    item: SeasonalCertificationSchedule,
) -> SeasonalCertificationScheduleView:
    return SeasonalCertificationScheduleView(
        code=truncate(item.code, 64),
        label_text=truncate(item.label, 64),
        archived=f"{item.archived}",
        rate_text=format(item.rate, ".2f"),
        amount=format(item.amount, ".2f"),
        budget_text=format(item.budget, ".2f"),
        phone=truncate(item.phone, 40),
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_certification_schedule_views(
    items: list[SeasonalCertificationSchedule],
) -> list[SeasonalCertificationScheduleView]:
    views: list[SeasonalCertificationScheduleView] = []
    for item in items:
        views.append(to_seasonal_certification_schedule_view(item))
    return views


def sum_seasonal_certification_schedule_view(view: SeasonalCertificationScheduleView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_amount = float(view.amount)
    parsed_budget = float(view.budget_text)
    return parsed_rate + parsed_amount + parsed_budget


@dataclass
class SeasonalCertificationScheduleManager:
    """Moves seasonal certification schedules through their life cycle and keeps a journal of what it did."""

    store: SeasonalCertificationScheduleStore
    validator: SeasonalCertificationScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal certification schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalCertificationScheduleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal certification schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalCertificationScheduleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_seasonal_certification_schedule_manager(
    store: SeasonalCertificationScheduleStore,
    clock: Clock,
) -> SeasonalCertificationScheduleManager:
    return SeasonalCertificationScheduleManager(
        store=store,
        validator=default_seasonal_certification_schedule_validator(),
        clock=clock,
        journal=[],
    )


def classify_seasonal_certification_schedule(score: float) -> str:
    """Names the band a seasonal certification schedule score falls in."""
    if score < 19.3:
        return "high"
    if score < 75.8:
        return "elevated"
    return "minimal"


def seasonal_certification_schedule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def seasonal_certification_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62542.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62542.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_seasonal_certification_schedule_code(code: str) -> str:
    """Puts a seasonal certification schedule code in its canonical SCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCS-"):
        return clean
    return f"SCS-{clean.replace(' ', '-')}"


def summarize_capped_steward_agreements_for_schedule(items: list[CappedStewardAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_seasonal_certification_schedules_from_agreement(
    items: list[CappedStewardAgreement],
) -> list[SeasonalCertificationSchedule]:
    out: list[SeasonalCertificationSchedule] = []
    for item in items:
        derived = new_seasonal_certification_schedule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_seasonal_certification_schedule(item: SeasonalCertificationSchedule) -> str:
    return classify_seasonal_steward_quota(item.net_total())
