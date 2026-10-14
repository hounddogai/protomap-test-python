"""Settle metric series name: reads acme.metrics.v1.MetricSeriesAdminService/InspectMetricSeries and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.audit.v1 import audit_event_query_service_pb2 as audit_v1_audit_event_query_service_pb2
from acme.audit.v1 import audit_event_query_service_pb2_grpc as audit_v1_audit_event_query_service_pb2_grpc
from acme.authorization.v1 import access_policy_query_service_pb2 as authorization_v1_access_policy_query_service_pb2
from acme.authorization.v1 import (
    access_policy_query_service_pb2_grpc as authorization_v1_access_policy_query_service_pb2_grpc,
)
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.dispatch.v1 import dispatch_order_service_pb2 as dispatch_v1_dispatch_order_service_pb2
from acme.dispatch.v1 import dispatch_order_service_pb2_grpc as dispatch_v1_dispatch_order_service_pb2_grpc
from acme.dispatch.v1 import dispatch_pb2 as dispatch_v1_dispatch_pb2
from acme.labeling.v1 import annotation_workflow_service_pb2 as labeling_v1_annotation_workflow_service_pb2
from acme.labeling.v1 import annotation_workflow_service_pb2_grpc as labeling_v1_annotation_workflow_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.metrics.v1 import metric_series_admin_service_pb2 as metrics_v1_metric_series_admin_service_pb2
from acme.metrics.v1 import metric_series_admin_service_pb2_grpc as metrics_v1_metric_series_admin_service_pb2_grpc


@dataclass(frozen=True)
class SettleMetricSeriesNameRecord:
    """What settle_metric_series_name keeps of each InspectMetricSeries response."""

    name: str
    code: str
    message: str


class SettleMetricSeriesNameDestination(Protocol):
    """Where settle_metric_series_name hands each record."""

    async def write(self, record: SettleMetricSeriesNameRecord) -> None: ...


class SettleMetricSeriesNameAccessPolicyQuery:
    """Hands records to acme.authorization.v1.AccessPolicyQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = authorization_v1_access_policy_query_service_pb2_grpc.AccessPolicyQueryServiceStub(channel)

    async def write(self, record: SettleMetricSeriesNameRecord) -> None:
        await self.stub.CountAccessPolicies(
            authorization_v1_access_policy_query_service_pb2.CountAccessPoliciesRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.name),
                filter=authorization_v1_access_policy_query_service_pb2.CountAccessPoliciesRequest.Filter(
                    region=record.message,
                ),
            ),
            timeout=30,
        )


class SettleMetricSeriesNameAnnotationWorkflow:
    """Passes records to acme.labeling.v1.AnnotationWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_workflow_service_pb2_grpc.AnnotationWorkflowServiceStub(channel)

    async def write(self, record: SettleMetricSeriesNameRecord) -> None:
        await self.stub.RetryAnnotationWorkflow(
            labeling_v1_annotation_workflow_service_pb2.RetryAnnotationWorkflowRequest(
                annotation=labeling_v1_labeling_pb2.Annotation(kind=record.name, source=record.code),
            ),
            timeout=30,
        )


class SettleMetricSeriesNameDispatchOrder:
    """Writes records to acme.dispatch.v1.DispatchOrderService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = dispatch_v1_dispatch_order_service_pb2_grpc.DispatchOrderServiceStub(channel)

    async def write(self, record: SettleMetricSeriesNameRecord) -> None:
        await self.stub.CreateDispatchOrder(
            dispatch_v1_dispatch_order_service_pb2.CreateDispatchOrderRequest(
                dispatch_order=dispatch_v1_dispatch_pb2.DispatchOrder(notes=record.message),
                request_id=record.code,
            ),
            timeout=30,
        )


class SettleMetricSeriesNameAuditEventQuery:
    """Passes records to acme.audit.v1.AuditEventQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = audit_v1_audit_event_query_service_pb2_grpc.AuditEventQueryServiceStub(channel)

    async def write(self, record: SettleMetricSeriesNameRecord) -> None:
        await self.stub.LookupAuditEvent(
            audit_v1_audit_event_query_service_pb2.LookupAuditEventRequest(
                audit_event_id=record.message,
            ),
            timeout=30,
        )


async def settle_metric_series_name(channel: grpc.aio.Channel) -> None:
    """Reads acme.metrics.v1.MetricSeriesAdminService/InspectMetricSeries and hands what it keeps to the sink of its
    kind.
    """
    source = metrics_v1_metric_series_admin_service_pb2_grpc.MetricSeriesAdminServiceStub(channel)
    response = await source.InspectMetricSeries(
        metrics_v1_metric_series_admin_service_pb2.InspectMetricSeriesRequest(metric_series_id="nightly-settle-metric-series-name"),
        timeout=30,
    )
    record = SettleMetricSeriesNameRecord(
        name=response.metric_series.name,
        code=response.metric_series.code,
        message=response.result.message,
    )
    sinks: dict[str, SettleMetricSeriesNameDestination] = {
        "access-policy-query": SettleMetricSeriesNameAccessPolicyQuery(channel),
        "annotation-workflow": SettleMetricSeriesNameAnnotationWorkflow(channel),
        "dispatch-order": SettleMetricSeriesNameDispatchOrder(channel),
        "audit-event-query": SettleMetricSeriesNameAuditEventQuery(channel),
    }
    await route_settle_metric_series_name(record, "annotation-workflow", sinks)


async def route_settle_metric_series_name(
    record: SettleMetricSeriesNameRecord,
    kind: str,
    sinks: dict[str,
    SettleMetricSeriesNameDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.write(record)
