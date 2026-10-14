"""Rolling sync run forecasts: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingSyncRunForecastStatus(StrEnum):
    """Where a rolling sync run forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingSyncRunForecast:
    """A rolling sync run forecast as the sync run team keeps it."""

    code: str
    name: str
    amount: float
    discount: float
    job_id: str
    approved: bool
    phone: str
    minimum: float
    status: RollingSyncRunForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingSyncRunForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingSyncRunForecastStatus) -> bool:
        match self.status:
            case RollingSyncRunForecastStatus.CREATED:
                return next_ == RollingSyncRunForecastStatus.VALIDATED or next_ == RollingSyncRunForecastStatus.PUBLISHED
            case RollingSyncRunForecastStatus.VALIDATED:
                return next_ == RollingSyncRunForecastStatus.PUBLISHED
            case RollingSyncRunForecastStatus.PUBLISHED:
                return next_ == RollingSyncRunForecastStatus.RETIRED
        return False

    def move_to(self, next_: RollingSyncRunForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling sync run forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling sync run forecast'} {self.code}"

    def net_load(self) -> float:
        return round(self.discount * self.amount, 2)

    def copy(self) -> RollingSyncRunForecast:
        return RollingSyncRunForecast(
            code=self.code,
            name=self.name,
            amount=self.amount,
            discount=self.discount,
            job_id=self.job_id,
            approved=self.approved,
            phone=self.phone,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_sync_run_forecast(code: str, name: str) -> RollingSyncRunForecast:
    """Starts a rolling sync run forecast in status created."""
    return RollingSyncRunForecast(
        code=code,
        name=name,
        amount=0.0,
        discount=0.0,
        job_id="",
        approved=False,
        phone="",
        minimum=0.0,
        status=RollingSyncRunForecastStatus.CREATED,
    )


class RollingSyncRunForecastRule(Protocol):
    """A rule a rolling sync run forecast must pass. Check returns its problems, or none."""

    def check(self, item: RollingSyncRunForecast) -> list[str]: ...


@dataclass
class RollingSyncRunForecastRequiredCodeRule:
    message: str

    def check(self, item: RollingSyncRunForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSyncRunForecastRequiredJobIdRule:
    message: str

    def check(self, item: RollingSyncRunForecast) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSyncRunForecastRequiredPhoneRule:
    message: str

    def check(self, item: RollingSyncRunForecast) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSyncRunForecastValidator:
    """Runs every rule of a rolling sync run forecast."""

    rules: list[RollingSyncRunForecastRule]

    def validate(self, item: RollingSyncRunForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingSyncRunForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingSyncRunForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_sync_run_forecast_validator() -> RollingSyncRunForecastValidator:
    return RollingSyncRunForecastValidator(
        rules=[RollingSyncRunForecastRequiredCodeRule(message="rolling sync run forecast needs an entry"), RollingSyncRunForecastRequiredJobIdRule(message="rolling sync run forecast needs an entry"), RollingSyncRunForecastRequiredPhoneRule(message="rolling sync run forecast needs this field")],
    )


class RollingSyncRunForecastStore(Protocol):
    """Keeps rolling sync run forecasts by code."""

    def find(self, code: str) -> RollingSyncRunForecast | None: ...

    def save(self, item: RollingSyncRunForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingSyncRunForecast]: ...


@dataclass
class MemoryRollingSyncRunForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingSyncRunForecast]
    order: list[str]

    def find(self, code: str) -> RollingSyncRunForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingSyncRunForecast) -> None:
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

    def list(self) -> list[RollingSyncRunForecast]:
        out: list[RollingSyncRunForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_sync_run_forecast_store() -> RollingSyncRunForecastStore:
    return MemoryRollingSyncRunForecastStore(items={}, order=[])


@dataclass
class CachedRollingSyncRunForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingSyncRunForecastStore
    entries: dict[str, RollingSyncRunForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingSyncRunForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingSyncRunForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingSyncRunForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingSyncRunForecast]:
        return self.inner.list()


def new_cached_rolling_sync_run_forecast_store(
    inner: MemoryRollingSyncRunForecastStore,
    ttl: int,
    clock: Clock,
) -> RollingSyncRunForecastStore:
    return CachedRollingSyncRunForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingSyncRunForecastQuery:
    """Selects rolling sync run forecasts. Empty fields match all."""

    name: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingSyncRunForecast) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingSyncRunForecast]) -> list[RollingSyncRunForecast]:
        matched: list[RollingSyncRunForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_sync_run_forecasts(
    store: RollingSyncRunForecastStore,
    query: RollingSyncRunForecastQuery,
) -> list[RollingSyncRunForecast]:
    return query.apply(store.list())


@dataclass
class RollingSyncRunForecastReport:
    """Totals of rolling sync run forecasts by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_rolling_sync_run_forecast_report(
    title: str,
    items: list[RollingSyncRunForecast],
    clock: Clock,
) -> RollingSyncRunForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return RollingSyncRunForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingSyncRunForecastService:
    """Moves rolling sync run forecasts through their life cycle and keeps a journal of what it did."""

    store: RollingSyncRunForecastStore
    validator: RollingSyncRunForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling sync run forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingSyncRunForecastStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling sync run forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingSyncRunForecastStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_rolling_sync_run_forecast_service(
    store: RollingSyncRunForecastStore,
    clock: Clock,
) -> RollingSyncRunForecastService:
    return RollingSyncRunForecastService(
        store=store,
        validator=default_rolling_sync_run_forecast_validator(),
        clock=clock,
        journal=[],
    )


def merge_rolling_sync_run_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_sync_run_forecast_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_rolling_sync_run_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-sync-run-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_sync_run_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31578.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31578.0:
            break
        spent += amount
        accepted += 1
    return accepted
