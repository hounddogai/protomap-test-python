"""Strict warehouse credit proposals: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictWarehouseCreditProposalStatus(StrEnum):
    """Where a strict warehouse credit proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictWarehouseCreditProposal:
    """One strict warehouse credit proposal, with what the planners need to act on it."""

    code: str
    title: str
    schema_version: int
    column: str
    model_id: str
    window_days: int
    owner_id: str
    limit: int
    status: StrictWarehouseCreditProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictWarehouseCreditProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictWarehouseCreditProposalStatus) -> bool:
        match self.status:
            case StrictWarehouseCreditProposalStatus.NEW:
                match next_:
                    case StrictWarehouseCreditProposalStatus.QUEUED:
                        return True
                return False
            case StrictWarehouseCreditProposalStatus.QUEUED:
                match next_:
                    case StrictWarehouseCreditProposalStatus.RUNNING | StrictWarehouseCreditProposalStatus.FAILED:
                        return True
                return False
            case StrictWarehouseCreditProposalStatus.RUNNING:
                return next_ == StrictWarehouseCreditProposalStatus.DONE or next_ == StrictWarehouseCreditProposalStatus.FAILED
            case StrictWarehouseCreditProposalStatus.DONE:
                return next_ == StrictWarehouseCreditProposalStatus.FAILED
        return False

    def move_to(self, next_: StrictWarehouseCreditProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict warehouse credit proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_volume(self) -> float:
        return round(float(self.window_days) + float(self.schema_version), 2)

    def copy(self) -> StrictWarehouseCreditProposal:
        return StrictWarehouseCreditProposal(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            column=self.column,
            model_id=self.model_id,
            window_days=self.window_days,
            owner_id=self.owner_id,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_warehouse_credit_proposal(code: str, title: str) -> StrictWarehouseCreditProposal:
    """Starts a strict warehouse credit proposal in status new."""
    return StrictWarehouseCreditProposal(
        code=code,
        title=title,
        schema_version=0,
        column="",
        model_id="",
        window_days=0,
        owner_id="",
        limit=0,
        status=StrictWarehouseCreditProposalStatus.NEW,
    )


class StrictWarehouseCreditProposalRule(Protocol):
    """A rule a strict warehouse credit proposal must pass. Check returns its problems, or none."""

    def check(self, item: StrictWarehouseCreditProposal) -> list[str]: ...


@dataclass
class StrictWarehouseCreditProposalModelIdLengthRule:
    max_length: int

    def check(self, item: StrictWarehouseCreditProposal) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictWarehouseCreditProposalRequiredModelIdRule:
    message: str

    def check(self, item: StrictWarehouseCreditProposal) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictWarehouseCreditProposalSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: StrictWarehouseCreditProposal) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class StrictWarehouseCreditProposalLimitRangeRule:
    min: int
    max: int

    def check(self, item: StrictWarehouseCreditProposal) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictWarehouseCreditProposalRequiredColumnRule:
    message: str

    def check(self, item: StrictWarehouseCreditProposal) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictWarehouseCreditProposalValidator:
    """Runs every rule of a strict warehouse credit proposal."""

    rules: list[StrictWarehouseCreditProposalRule]

    def validate(self, item: StrictWarehouseCreditProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictWarehouseCreditProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictWarehouseCreditProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_warehouse_credit_proposal_validator() -> StrictWarehouseCreditProposalValidator:
    return StrictWarehouseCreditProposalValidator(
        rules=[StrictWarehouseCreditProposalModelIdLengthRule(max_length=86400), StrictWarehouseCreditProposalRequiredModelIdRule(message="strict warehouse credit proposal needs an entry"), StrictWarehouseCreditProposalSchemaVersionRangeRule(min=120, max=255), StrictWarehouseCreditProposalLimitRangeRule(min=64, max=3600), StrictWarehouseCreditProposalRequiredColumnRule(message="strict warehouse credit proposal needs an entry")],
    )


class StrictWarehouseCreditProposalStore(Protocol):
    """Keeps strict warehouse credit proposals by code."""

    def find(self, code: str) -> StrictWarehouseCreditProposal | None: ...

    def save(self, item: StrictWarehouseCreditProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictWarehouseCreditProposal]: ...


@dataclass
class MemoryStrictWarehouseCreditProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictWarehouseCreditProposal]
    order: list[str]

    def find(self, code: str) -> StrictWarehouseCreditProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictWarehouseCreditProposal) -> None:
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

    def list(self) -> list[StrictWarehouseCreditProposal]:
        out: list[StrictWarehouseCreditProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_warehouse_credit_proposal_store() -> StrictWarehouseCreditProposalStore:
    return MemoryStrictWarehouseCreditProposalStore(items={}, order=[])


@dataclass
class CachedStrictWarehouseCreditProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictWarehouseCreditProposalStore
    entries: dict[str, StrictWarehouseCreditProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictWarehouseCreditProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictWarehouseCreditProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictWarehouseCreditProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictWarehouseCreditProposal]:
        return self.inner.list()


def new_cached_strict_warehouse_credit_proposal_store(
    inner: MemoryStrictWarehouseCreditProposalStore,
    ttl: int,
    clock: Clock,
) -> StrictWarehouseCreditProposalStore:
    return CachedStrictWarehouseCreditProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictWarehouseCreditProposalQuery:
    """Selects strict warehouse credit proposals. Empty fields match all."""

    title: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictWarehouseCreditProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictWarehouseCreditProposal]) -> list[StrictWarehouseCreditProposal]:
        matched: list[StrictWarehouseCreditProposal] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_warehouse_credit_proposals(
    store: StrictWarehouseCreditProposalStore,
    query: StrictWarehouseCreditProposalQuery,
) -> list[StrictWarehouseCreditProposal]:
    return query.apply(store.list())


class StrictWarehouseCreditProposalAdjuster(Protocol):
    """One step of the strict warehouse credit proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictWarehouseCreditProposal, value: float) -> float: ...


@dataclass
class TieredStrictWarehouseCreditProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictWarehouseCreditProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStrictWarehouseCreditProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictWarehouseCreditProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapStrictWarehouseCreditProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictWarehouseCreditProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleStrictWarehouseCreditProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StrictWarehouseCreditProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictWarehouseCreditProposalLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: StrictWarehouseCreditProposal, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class PercentStrictWarehouseCreditProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictWarehouseCreditProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictWarehouseCreditProposalEngine:
    """Runs the strict warehouse credit proposal steps in order and keeps a trace of each."""

    steps: list[StrictWarehouseCreditProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictWarehouseCreditProposal) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictWarehouseCreditProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_warehouse_credit_proposal_engine() -> StrictWarehouseCreditProposalEngine:
    return StrictWarehouseCreditProposalEngine(
        steps=[TieredStrictWarehouseCreditProposalAdjuster(bounds=[3850.0, 4267.0, 4692.0, 6930.0], rates=[0.97, 0.93, 0.82, 1.15]), MinimumStrictWarehouseCreditProposalAdjuster(minimum=36.8), CapStrictWarehouseCreditProposalAdjuster(cap=22885.0), TitleStrictWarehouseCreditProposalAdjuster(factors={"south": 0.91, "retail": 1.08}), StrictWarehouseCreditProposalLimitOffsetAdjuster(weight=1.61), PercentStrictWarehouseCreditProposalAdjuster(percent=-9.6)],
        trace=[],
        floor=4.3,
        ceiling=81570.7,
    )


@dataclass
class StrictWarehouseCreditProposalView:
    """How screens and exports show a strict warehouse credit proposal."""

    code: str
    title: str
    schema_version: str
    column: str
    model_id: str
    window_days: str
    owner_id: str
    limit: str
    status_label: str


def to_strict_warehouse_credit_proposal_view(
    item: StrictWarehouseCreditProposal,
) -> StrictWarehouseCreditProposalView:
    return StrictWarehouseCreditProposalView(
        code=truncate(item.code, 120),
        title=item.title,
        schema_version=str(item.schema_version),
        column=item.column,
        model_id=item.model_id,
        window_days=str(item.window_days),
        owner_id=truncate(item.owner_id, 80),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_strict_warehouse_credit_proposal_views(
    items: list[StrictWarehouseCreditProposal],
) -> list[StrictWarehouseCreditProposalView]:
    views: list[StrictWarehouseCreditProposalView] = []
    for item in items:
        views.append(to_strict_warehouse_credit_proposal_view(item))
    return views


def sum_strict_warehouse_credit_proposal_view(view: StrictWarehouseCreditProposalView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_window_days = int(view.window_days)
    parsed_limit = int(view.limit)
    return float(parsed_schema_version) + float(parsed_window_days) + float(parsed_limit)


@dataclass
class StrictWarehouseCreditProposalService:
    """Moves strict warehouse credit proposals through their life cycle and keeps a journal of what it did."""

    store: StrictWarehouseCreditProposalStore
    validator: StrictWarehouseCreditProposalValidator
    clock: Clock
    journal: list[str]
    engine: StrictWarehouseCreditProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict warehouse credit proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictWarehouseCreditProposalStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict warehouse credit proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictWarehouseCreditProposalStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict warehouse credit proposal {code} not found")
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


def new_strict_warehouse_credit_proposal_service(
    store: StrictWarehouseCreditProposalStore,
    clock: Clock,
) -> StrictWarehouseCreditProposalService:
    return StrictWarehouseCreditProposalService(
        store=store,
        validator=default_strict_warehouse_credit_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_warehouse_credit_proposal_engine(),
    )


def probe_strict_warehouse_credit_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-warehouse-credit-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_strict_warehouse_credit_proposal_code(code: str) -> str:
    """Puts a strict warehouse credit proposal code in its canonical SWCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SWCP-"):
        return clean
    return f"SWCP-{clean.replace(' ', '-')}"
