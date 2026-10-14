"""Scheduled experiment requests: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledExperimentRequestStatus(StrEnum):
    """Where a scheduled experiment request is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledExperimentRequest:
    """A scheduled experiment request. Its code is unique within a tenant."""

    code: str
    title: str
    contact_email: str
    description: str
    weight: float
    discount: float
    quantity: int
    status: ScheduledExperimentRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExperimentRequestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledExperimentRequestStatus) -> bool:
        match self.status:
            case ScheduledExperimentRequestStatus.REQUESTED:
                return next_ == ScheduledExperimentRequestStatus.REVOKED
            case ScheduledExperimentRequestStatus.GRANTED:
                return next_ == ScheduledExperimentRequestStatus.REVOKED
            case ScheduledExperimentRequestStatus.REVOKED:
                match next_:
                    case ScheduledExperimentRequestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledExperimentRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled experiment request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled experiment request'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.quantity) + self.discount, 2)

    def copy(self) -> ScheduledExperimentRequest:
        return ScheduledExperimentRequest(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            description=self.description,
            weight=self.weight,
            discount=self.discount,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_experiment_request(code: str, title: str) -> ScheduledExperimentRequest:
    """Starts a scheduled experiment request in status requested."""
    return ScheduledExperimentRequest(
        code=code,
        title=title,
        contact_email="",
        description="",
        weight=0.0,
        discount=0.0,
        quantity=0,
        status=ScheduledExperimentRequestStatus.REQUESTED,
    )


class ScheduledExperimentRequestRule(Protocol):
    """A rule a scheduled experiment request must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledExperimentRequest) -> list[str]: ...


@dataclass
class ScheduledExperimentRequestRequiredContactEmailRule:
    message: str

    def check(self, item: ScheduledExperimentRequest) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExperimentRequestDescriptionLengthRule:
    max_length: int

    def check(self, item: ScheduledExperimentRequest) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExperimentRequestDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledExperimentRequest) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class ScheduledExperimentRequestRequiredTitleRule:
    message: str

    def check(self, item: ScheduledExperimentRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExperimentRequestRequiredDescriptionRule:
    message: str

    def check(self, item: ScheduledExperimentRequest) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExperimentRequestAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ScheduledExperimentRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is too long"]
        return []


@dataclass
class ScheduledExperimentRequestValidator:
    """Runs every rule of a scheduled experiment request."""

    rules: list[ScheduledExperimentRequestRule]

    def validate(self, item: ScheduledExperimentRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledExperimentRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledExperimentRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_experiment_request_validator() -> ScheduledExperimentRequestValidator:
    return ScheduledExperimentRequestValidator(
        rules=[ScheduledExperimentRequestRequiredContactEmailRule(message="scheduled experiment request needs a value"), ScheduledExperimentRequestDescriptionLengthRule(max_length=80), ScheduledExperimentRequestDiscountRangeRule(min=5.2, max=1707.2), ScheduledExperimentRequestRequiredTitleRule(message="scheduled experiment request needs a value"), ScheduledExperimentRequestRequiredDescriptionRule(message="scheduled experiment request needs a value"), ScheduledExperimentRequestAllowedTitleRule(allowed=["weighted", "lenient", "strict"])],
    )


class ScheduledExperimentRequestStore(Protocol):
    """Keeps scheduled experiment requests by code."""

    def find(self, code: str) -> ScheduledExperimentRequest | None: ...

    def save(self, item: ScheduledExperimentRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledExperimentRequest]: ...


@dataclass
class MemoryScheduledExperimentRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledExperimentRequest]
    order: list[str]

    def find(self, code: str) -> ScheduledExperimentRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledExperimentRequest) -> None:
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

    def list(self) -> list[ScheduledExperimentRequest]:
        out: list[ScheduledExperimentRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_experiment_request_store() -> ScheduledExperimentRequestStore:
    return MemoryScheduledExperimentRequestStore(items={}, order=[])


@dataclass
class CachedScheduledExperimentRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledExperimentRequestStore
    entries: dict[str, ScheduledExperimentRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledExperimentRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledExperimentRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledExperimentRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledExperimentRequest]:
        return self.inner.list()


def new_cached_scheduled_experiment_request_store(
    inner: MemoryScheduledExperimentRequestStore,
    ttl: int,
    clock: Clock,
) -> ScheduledExperimentRequestStore:
    return CachedScheduledExperimentRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledExperimentRequestQuery:
    """Selects scheduled experiment requests. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledExperimentRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledExperimentRequest]) -> list[ScheduledExperimentRequest]:
        matched: list[ScheduledExperimentRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_experiment_requests(
    store: ScheduledExperimentRequestStore,
    query: ScheduledExperimentRequestQuery,
) -> list[ScheduledExperimentRequest]:
    return query.apply(store.list())


class ScheduledExperimentRequestStep(Protocol):
    """One step of the scheduled experiment request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledExperimentRequest, value: float) -> float: ...


@dataclass
class TitleScheduledExperimentRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ScheduledExperimentRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumScheduledExperimentRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledExperimentRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentScheduledExperimentRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledExperimentRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledExperimentRequestEngine:
    """Runs the scheduled experiment request steps in order and keeps a trace of each."""

    steps: list[ScheduledExperimentRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledExperimentRequest) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledExperimentRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_experiment_request_engine() -> ScheduledExperimentRequestEngine:
    return ScheduledExperimentRequestEngine(
        steps=[TitleScheduledExperimentRequestAdjuster(factors={"east": 1.36, "south": 0.75, "central": 0.94}), MinimumScheduledExperimentRequestAdjuster(minimum=20.6), PercentScheduledExperimentRequestAdjuster(percent=21.7)],
        trace=[],
        floor=4.9,
        ceiling=19262.9,
    )


@dataclass
class ScheduledExperimentRequestView:
    """How screens and exports show a scheduled experiment request."""

    code: str
    title: str
    contact_email_text: str
    description_text: str
    weight: str
    discount: str
    quantity: str
    status_label: str


def to_scheduled_experiment_request_view(item: ScheduledExperimentRequest) -> ScheduledExperimentRequestView:
    return ScheduledExperimentRequestView(
        code=item.code,
        title=truncate(item.title, 120),
        contact_email_text=item.contact_email,
        description_text=item.description,
        weight=format(item.weight, ".2f"),
        discount=format(item.discount, ".2f"),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_experiment_request_views(
    items: list[ScheduledExperimentRequest],
) -> list[ScheduledExperimentRequestView]:
    views: list[ScheduledExperimentRequestView] = []
    for item in items:
        views.append(to_scheduled_experiment_request_view(item))
    return views


def sum_scheduled_experiment_request_view(view: ScheduledExperimentRequestView) -> float:
    parsed_weight = float(view.weight)
    parsed_discount = float(view.discount)
    parsed_quantity = int(view.quantity)
    return parsed_weight + parsed_discount + float(parsed_quantity)


@dataclass
class ScheduledExperimentRequestReport:
    """Totals of scheduled experiment requests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_scheduled_experiment_request_report(
    title: str,
    items: list[ScheduledExperimentRequest],
    clock: Clock,
) -> ScheduledExperimentRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledExperimentRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledExperimentRequestService:
    """Moves scheduled experiment requests through their life cycle and keeps a journal of what it did."""

    store: ScheduledExperimentRequestStore
    validator: ScheduledExperimentRequestValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledExperimentRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled experiment request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledExperimentRequestStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled experiment request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledExperimentRequestStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled experiment request {code} not found")
        result = self.engine.compute(item)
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


def new_scheduled_experiment_request_service(
    store: ScheduledExperimentRequestStore,
    clock: Clock,
) -> ScheduledExperimentRequestService:
    return ScheduledExperimentRequestService(
        store=store,
        validator=default_scheduled_experiment_request_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_experiment_request_engine(),
    )


def probe_scheduled_experiment_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-experiment-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_scheduled_experiment_request_code(code: str) -> str:
    """Puts a scheduled experiment request code in its canonical SER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SER-"):
        return clean
    return f"SER-{clean.replace(' ', '-')}"
