"""Default storage tier targets: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultStorageTierTargetStatus(StrEnum):
    """Where a default storage tier target is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultStorageTierTarget:
    """A default storage tier target as the storage tier team keeps it."""

    code: str
    name: str
    rate: float
    summary: str
    locale: str
    currency: str
    revision: int
    channel: str
    weight: float
    phone: str
    status: DefaultStorageTierTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultStorageTierTargetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultStorageTierTargetStatus) -> bool:
        match self.status:
            case DefaultStorageTierTargetStatus.IDLE:
                return next_ == DefaultStorageTierTargetStatus.WARMING or next_ == DefaultStorageTierTargetStatus.DRAINING
            case DefaultStorageTierTargetStatus.WARMING:
                match next_:
                    case DefaultStorageTierTargetStatus.READY | DefaultStorageTierTargetStatus.STOPPED:
                        return True
                return False
            case DefaultStorageTierTargetStatus.READY:
                match next_:
                    case DefaultStorageTierTargetStatus.STOPPED:
                        return True
                return False
            case DefaultStorageTierTargetStatus.DRAINING:
                return next_ == DefaultStorageTierTargetStatus.STOPPED
        return False

    def move_to(self, next_: DefaultStorageTierTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default storage tier target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_exposure(self) -> float:
        return round(float(self.revision) + self.weight, 2)

    def copy(self) -> DefaultStorageTierTarget:
        return DefaultStorageTierTarget(
            code=self.code,
            name=self.name,
            rate=self.rate,
            summary=self.summary,
            locale=self.locale,
            currency=self.currency,
            revision=self.revision,
            channel=self.channel,
            weight=self.weight,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_default_storage_tier_target(code: str, name: str) -> DefaultStorageTierTarget:
    """Starts a default storage tier target in status idle."""
    return DefaultStorageTierTarget(
        code=code,
        name=name,
        rate=0.0,
        summary="",
        locale="",
        currency="",
        revision=0,
        channel="",
        weight=0.0,
        phone="",
        status=DefaultStorageTierTargetStatus.IDLE,
    )


class DefaultStorageTierTargetRule(Protocol):
    """A rule a default storage tier target must pass. Check returns its problems, or none."""

    def check(self, item: DefaultStorageTierTarget) -> list[str]: ...


@dataclass
class DefaultStorageTierTargetCodeLengthRule:
    max_length: int

    def check(self, item: DefaultStorageTierTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultStorageTierTargetNameLengthRule:
    max_length: int

    def check(self, item: DefaultStorageTierTarget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultStorageTierTargetRequiredNameRule:
    message: str

    def check(self, item: DefaultStorageTierTarget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultStorageTierTargetValidator:
    """Runs every rule of a default storage tier target."""

    rules: list[DefaultStorageTierTargetRule]

    def validate(self, item: DefaultStorageTierTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultStorageTierTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultStorageTierTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_storage_tier_target_validator() -> DefaultStorageTierTargetValidator:
    return DefaultStorageTierTargetValidator(
        rules=[DefaultStorageTierTargetCodeLengthRule(max_length=16), DefaultStorageTierTargetNameLengthRule(max_length=64), DefaultStorageTierTargetRequiredNameRule(message="default storage tier target needs a value")],
    )


class DefaultStorageTierTargetStore(Protocol):
    """Keeps default storage tier targets by code."""

    def find(self, code: str) -> DefaultStorageTierTarget | None: ...

    def save(self, item: DefaultStorageTierTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultStorageTierTarget]: ...


@dataclass
class MemoryDefaultStorageTierTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultStorageTierTarget]
    order: list[str]

    def find(self, code: str) -> DefaultStorageTierTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultStorageTierTarget) -> None:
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

    def list(self) -> list[DefaultStorageTierTarget]:
        out: list[DefaultStorageTierTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_storage_tier_target_store() -> DefaultStorageTierTargetStore:
    return MemoryDefaultStorageTierTargetStore(items={}, order=[])


@dataclass
class CachedDefaultStorageTierTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultStorageTierTargetStore
    entries: dict[str, DefaultStorageTierTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultStorageTierTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultStorageTierTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultStorageTierTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultStorageTierTarget]:
        return self.inner.list()


def new_cached_default_storage_tier_target_store(
    inner: MemoryDefaultStorageTierTargetStore,
    ttl: int,
    clock: Clock,
) -> DefaultStorageTierTargetStore:
    return CachedDefaultStorageTierTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultStorageTierTargetQuery:
    """Selects default storage tier targets. Empty fields match all."""

    locale: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultStorageTierTarget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultStorageTierTarget]) -> list[DefaultStorageTierTarget]:
        matched: list[DefaultStorageTierTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_storage_tier_targets(
    store: DefaultStorageTierTargetStore,
    query: DefaultStorageTierTargetQuery,
) -> list[DefaultStorageTierTarget]:
    return query.apply(store.list())


@dataclass
class DefaultStorageTierTargetView:
    """How screens and exports show a default storage tier target."""

    code: str
    name_text: str
    rate: str
    summary: str
    locale: str
    currency: str
    revision_text: str
    channel: str
    weight: str
    phone: str
    status_label: str


def to_default_storage_tier_target_view(item: DefaultStorageTierTarget) -> DefaultStorageTierTargetView:
    return DefaultStorageTierTargetView(
        code=item.code,
        name_text=truncate(item.name, 40),
        rate=format(item.rate, ".2f"),
        summary=truncate(item.summary, 64),
        locale=item.locale,
        currency=truncate(item.currency, 40),
        revision_text=str(item.revision),
        channel=item.channel,
        weight=format(item.weight, ".2f"),
        phone=truncate(item.phone, 64),
        status_label=f"{item.status}".upper(),
    )


def to_default_storage_tier_target_views(
    items: list[DefaultStorageTierTarget],
) -> list[DefaultStorageTierTargetView]:
    views: list[DefaultStorageTierTargetView] = []
    for item in items:
        views.append(to_default_storage_tier_target_view(item))
    return views


def sum_default_storage_tier_target_view(view: DefaultStorageTierTargetView) -> float:
    parsed_rate = float(view.rate)
    parsed_revision = int(view.revision_text)
    parsed_weight = float(view.weight)
    return parsed_rate + float(parsed_revision) + parsed_weight


@dataclass
class DefaultStorageTierTargetReport:
    """Totals of default storage tier targets by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_default_storage_tier_target_report(
    title: str,
    items: list[DefaultStorageTierTarget],
    clock: Clock,
) -> DefaultStorageTierTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DefaultStorageTierTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultStorageTierTargetService:
    """Moves default storage tier targets through their life cycle and keeps a journal of what it did."""

    store: DefaultStorageTierTargetStore
    validator: DefaultStorageTierTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default storage tier target {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultStorageTierTargetStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default storage tier target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultStorageTierTargetStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_default_storage_tier_target_service(
    store: DefaultStorageTierTargetStore,
    clock: Clock,
) -> DefaultStorageTierTargetService:
    return DefaultStorageTierTargetService(
        store=store,
        validator=default_default_storage_tier_target_validator(),
        clock=clock,
        journal=[],
    )


def default_storage_tier_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39134.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39134.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_default_storage_tier_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-storage-tier-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def default_storage_tier_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def default_storage_tier_target_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
