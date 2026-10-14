"""Dead letter baselines: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeadLetterBaselineStatus(StrEnum):
    """Where a dead letter baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DeadLetterBaseline:
    """A dead letter baseline as the dead letter team keeps it."""

    code: str
    name: str
    currency: str
    contact_email: str
    region: str
    amount: float
    retries: int
    status: DeadLetterBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterBaselineStatus) -> bool:
        match self.status:
            case DeadLetterBaselineStatus.REQUESTED:
                return next_ == DeadLetterBaselineStatus.REVOKED or next_ == DeadLetterBaselineStatus.EXPIRED
            case DeadLetterBaselineStatus.GRANTED:
                return next_ == DeadLetterBaselineStatus.REVOKED or next_ == DeadLetterBaselineStatus.EXPIRED
            case DeadLetterBaselineStatus.REVOKED:
                match next_:
                    case DeadLetterBaselineStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_volume(self) -> float:
        return round(self.amount - float(self.retries), 2)

    def copy(self) -> DeadLetterBaseline:
        return DeadLetterBaseline(
            code=self.code,
            name=self.name,
            currency=self.currency,
            contact_email=self.contact_email,
            region=self.region,
            amount=self.amount,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_dead_letter_baseline(code: str, name: str) -> DeadLetterBaseline:
    """Starts a dead letter baseline in status requested."""
    return DeadLetterBaseline(
        code=code,
        name=name,
        currency="",
        contact_email="",
        region="",
        amount=0.0,
        retries=0,
        status=DeadLetterBaselineStatus.REQUESTED,
    )


class DeadLetterBaselineRule(Protocol):
    """A rule a dead letter baseline must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterBaseline) -> list[str]: ...


@dataclass
class DeadLetterBaselineRequiredCodeRule:
    message: str

    def check(self, item: DeadLetterBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterBaselineRequiredNameRule:
    message: str

    def check(self, item: DeadLetterBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterBaselineNameLengthRule:
    max_length: int

    def check(self, item: DeadLetterBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterBaselineValidator:
    """Runs every rule of a dead letter baseline."""

    rules: list[DeadLetterBaselineRule]

    def validate(self, item: DeadLetterBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_baseline_validator() -> DeadLetterBaselineValidator:
    return DeadLetterBaselineValidator(
        rules=[DeadLetterBaselineRequiredCodeRule(message="dead letter baseline needs an entry"), DeadLetterBaselineRequiredNameRule(message="dead letter baseline needs an entry"), DeadLetterBaselineNameLengthRule(max_length=64)],
    )


class DeadLetterBaselineStore(Protocol):
    """Keeps dead letter baselines by code."""

    def find(self, code: str) -> DeadLetterBaseline | None: ...

    def save(self, item: DeadLetterBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterBaseline]: ...


@dataclass
class MemoryDeadLetterBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterBaseline]
    order: list[str]

    def find(self, code: str) -> DeadLetterBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterBaseline) -> None:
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

    def list(self) -> list[DeadLetterBaseline]:
        out: list[DeadLetterBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_baseline_store() -> DeadLetterBaselineStore:
    return MemoryDeadLetterBaselineStore(items={}, order=[])


@dataclass
class CachedDeadLetterBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterBaselineStore
    entries: dict[str, DeadLetterBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterBaseline]:
        return self.inner.list()


def new_cached_dead_letter_baseline_store(
    inner: MemoryDeadLetterBaselineStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterBaselineStore:
    return CachedDeadLetterBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeadLetterBaselineQuery:
    """Selects dead letter baselines. Empty fields match all."""

    region: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterBaseline) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterBaseline]) -> list[DeadLetterBaseline]:
        matched: list[DeadLetterBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_baselines(
    store: DeadLetterBaselineStore,
    query: DeadLetterBaselineQuery,
) -> list[DeadLetterBaseline]:
    return query.apply(store.list())


@dataclass
class DeadLetterBaselineReport:
    """Totals of dead letter baselines by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_dead_letter_baseline_report(
    title: str,
    items: list[DeadLetterBaseline],
    clock: Clock,
) -> DeadLetterBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return DeadLetterBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_dead_letter_baseline(score: float) -> str:
    """Names the band a dead letter baseline score falls in."""
    if score < 65.1:
        return "watch"
    if score < 75.4:
        return "medium"
    return "high"


def dead_letter_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_dead_letter_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_dead_letter_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
