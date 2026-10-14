"""Regional training run requests: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RegionalTrainingRunRequestStatus(StrEnum):
    """Where a regional training run request is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalTrainingRunRequest:
    """A regional training run request as the training run team keeps it."""

    code: str
    label: str
    unit: str
    cost: float
    priority: int
    tags: list[str]
    sample_rate: float
    segment: str
    archived: bool
    dataset_id: str
    status: RegionalTrainingRunRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalTrainingRunRequestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalTrainingRunRequestStatus) -> bool:
        match self.status:
            case RegionalTrainingRunRequestStatus.CREATED:
                return next_ == RegionalTrainingRunRequestStatus.RETIRED
            case RegionalTrainingRunRequestStatus.VALIDATED:
                match next_:
                    case RegionalTrainingRunRequestStatus.PUBLISHED | RegionalTrainingRunRequestStatus.RETIRED:
                        return True
                return False
            case RegionalTrainingRunRequestStatus.PUBLISHED:
                match next_:
                    case RegionalTrainingRunRequestStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalTrainingRunRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional training run request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional training run request'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(self.sample_rate - self.cost, 2)

    def copy(self) -> RegionalTrainingRunRequest:
        return RegionalTrainingRunRequest(
            code=self.code,
            label=self.label,
            unit=self.unit,
            cost=self.cost,
            priority=self.priority,
            tags=self.tags,
            sample_rate=self.sample_rate,
            segment=self.segment,
            archived=self.archived,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_regional_training_run_request(code: str, label: str) -> RegionalTrainingRunRequest:
    """Starts a regional training run request in status created."""
    return RegionalTrainingRunRequest(
        code=code,
        label=label,
        unit="",
        cost=0.0,
        priority=0,
        tags=[],
        sample_rate=0.0,
        segment="",
        archived=False,
        dataset_id="",
        status=RegionalTrainingRunRequestStatus.CREATED,
    )


class RegionalTrainingRunRequestRule(Protocol):
    """A rule a regional training run request must pass. Check returns its problems, or none."""

    def check(self, item: RegionalTrainingRunRequest) -> list[str]: ...


@dataclass
class RegionalTrainingRunRequestLabelLengthRule:
    max_length: int

    def check(self, item: RegionalTrainingRunRequest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalTrainingRunRequestCodePrefixRule:
    prefix: str

    def check(self, item: RegionalTrainingRunRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalTrainingRunRequestRequiredUnitRule:
    message: str

    def check(self, item: RegionalTrainingRunRequest) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalTrainingRunRequestValidator:
    """Runs every rule of a regional training run request."""

    rules: list[RegionalTrainingRunRequestRule]

    def validate(self, item: RegionalTrainingRunRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalTrainingRunRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalTrainingRunRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_training_run_request_validator() -> RegionalTrainingRunRequestValidator:
    return RegionalTrainingRunRequestValidator(
        rules=[RegionalTrainingRunRequestLabelLengthRule(max_length=1000), RegionalTrainingRunRequestCodePrefixRule(prefix="ACM"), RegionalTrainingRunRequestRequiredUnitRule(message="regional training run request needs an entry")],
    )


class RegionalTrainingRunRequestStore(Protocol):
    """Keeps regional training run requests by code."""

    def find(self, code: str) -> RegionalTrainingRunRequest | None: ...

    def save(self, item: RegionalTrainingRunRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalTrainingRunRequest]: ...


@dataclass
class MemoryRegionalTrainingRunRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalTrainingRunRequest]
    order: list[str]

    def find(self, code: str) -> RegionalTrainingRunRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalTrainingRunRequest) -> None:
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

    def list(self) -> list[RegionalTrainingRunRequest]:
        out: list[RegionalTrainingRunRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_training_run_request_store() -> RegionalTrainingRunRequestStore:
    return MemoryRegionalTrainingRunRequestStore(items={}, order=[])


@dataclass
class CachedRegionalTrainingRunRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalTrainingRunRequestStore
    entries: dict[str, RegionalTrainingRunRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalTrainingRunRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalTrainingRunRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalTrainingRunRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalTrainingRunRequest]:
        return self.inner.list()


def new_cached_regional_training_run_request_store(
    inner: MemoryRegionalTrainingRunRequestStore,
    ttl: int,
    clock: Clock,
) -> RegionalTrainingRunRequestStore:
    return CachedRegionalTrainingRunRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalTrainingRunRequestQuery:
    """Selects regional training run requests. Empty fields match all."""

    unit: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalTrainingRunRequest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalTrainingRunRequest]) -> list[RegionalTrainingRunRequest]:
        matched: list[RegionalTrainingRunRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_training_run_requests(
    store: RegionalTrainingRunRequestStore,
    query: RegionalTrainingRunRequestQuery,
) -> list[RegionalTrainingRunRequest]:
    return query.apply(store.list())


class RegionalTrainingRunRequestStep(Protocol):
    """One step of the regional training run request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalTrainingRunRequest, value: float) -> float: ...


@dataclass
class RoundingRegionalTrainingRunRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalTrainingRunRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRegionalTrainingRunRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalTrainingRunRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRegionalTrainingRunRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalTrainingRunRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRegionalTrainingRunRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalTrainingRunRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRegionalTrainingRunRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalTrainingRunRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitRegionalTrainingRunRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: RegionalTrainingRunRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalTrainingRunRequestEngine:
    """Runs the regional training run request steps in order and keeps a trace of each."""

    steps: list[RegionalTrainingRunRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalTrainingRunRequest) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[RegionalTrainingRunRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_training_run_request_engine(flags: Registry) -> RegionalTrainingRunRequestEngine:
    return RegionalTrainingRunRequestEngine(
        steps=[RoundingRegionalTrainingRunRequestAdjuster(step=1.0), CapRegionalTrainingRunRequestAdjuster(cap=34170.0), MinimumRegionalTrainingRunRequestAdjuster(minimum=6.7), FlaggedRegionalTrainingRunRequestAdjuster(flags=flags, flag="regional-training-run-request-capped", percent=-2.0), PercentRegionalTrainingRunRequestAdjuster(percent=23.4), UnitRegionalTrainingRunRequestAdjuster(factors={"south": 1.29, "retail": 1.38, "online": 1.24})],
        trace=[],
        floor=3.7,
        ceiling=69450.2,
    )


@dataclass
class RegionalTrainingRunRequestView:
    """How screens and exports show a regional training run request."""

    code: str
    label: str
    unit: str
    cost_text: str
    priority: str
    sample_rate: str
    segment: str
    archived: str
    dataset_id_text: str
    status_label: str


def to_regional_training_run_request_view(item: RegionalTrainingRunRequest) -> RegionalTrainingRunRequestView:
    return RegionalTrainingRunRequestView(
        code=item.code,
        label=item.label,
        unit=item.unit,
        cost_text=format(item.cost, ".2f"),
        priority=str(item.priority),
        sample_rate=format(item.sample_rate, ".2f"),
        segment=item.segment,
        archived=f"{item.archived}",
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_regional_training_run_request_views(
    items: list[RegionalTrainingRunRequest],
) -> list[RegionalTrainingRunRequestView]:
    views: list[RegionalTrainingRunRequestView] = []
    for item in items:
        views.append(to_regional_training_run_request_view(item))
    return views


def sum_regional_training_run_request_view(view: RegionalTrainingRunRequestView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_priority = int(view.priority)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_cost + float(parsed_priority) + parsed_sample_rate


@dataclass
class RegionalTrainingRunRequestService:
    """Moves regional training run requests through their life cycle and keeps a journal of what it did."""

    store: RegionalTrainingRunRequestStore
    validator: RegionalTrainingRunRequestValidator
    clock: Clock
    journal: list[str]
    engine: RegionalTrainingRunRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional training run request {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalTrainingRunRequestStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional training run request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalTrainingRunRequestStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional training run request {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_regional_training_run_request_service(
    store: RegionalTrainingRunRequestStore,
    clock: Clock,
    flags: Registry,
) -> RegionalTrainingRunRequestService:
    return RegionalTrainingRunRequestService(
        store=store,
        validator=default_regional_training_run_request_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_training_run_request_engine(flags),
    )


def regional_training_run_request_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_regional_training_run_request_code(code: str) -> str:
    """Puts a regional training run request code in its canonical RTRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RTRR-"):
        return clean
    return f"RTRR-{clean.replace(' ', '-')}"


def classify_regional_training_run_request(score: float) -> str:
    """Names the band a regional training run request score falls in."""
    if score < 6.3:
        return "watch"
    if score < 68.6:
        return "ok"
    return "elevated"


def regional_training_run_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61372.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61372.0:
            break
        spent += amount
        accepted += 1
    return accepted
