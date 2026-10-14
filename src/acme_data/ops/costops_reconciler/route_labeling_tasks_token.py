"""Route labeling tasks token: reads acme.labeling.v1.LabelingTaskQueryService/FindLabelingTasks and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import cohort_lifecycle_service_pb2 as analytics_v1_cohort_lifecycle_service_pb2
from acme.analytics.v1 import cohort_lifecycle_service_pb2_grpc as analytics_v1_cohort_lifecycle_service_pb2_grpc
from acme.featurestore.v1 import (
    feature_value_workflow_service_pb2 as featurestore_v1_feature_value_workflow_service_pb2,
)
from acme.featurestore.v1 import (
    feature_value_workflow_service_pb2_grpc as featurestore_v1_feature_value_workflow_service_pb2_grpc,
)
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.labeling.v1 import labeling_task_query_service_pb2 as labeling_v1_labeling_task_query_service_pb2
from acme.labeling.v1 import labeling_task_query_service_pb2_grpc as labeling_v1_labeling_task_query_service_pb2_grpc
from acme.lineage.v1 import lineage_node_calculation_service_pb2 as lineage_v1_lineage_node_calculation_service_pb2
from acme.lineage.v1 import (
    lineage_node_calculation_service_pb2_grpc as lineage_v1_lineage_node_calculation_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RouteLabelingTasksTokenRecord:
    """What route_labeling_tasks_token keeps of each FindLabelingTasks response."""

    next_page_token: str
    correlation_id: str
    status: str


class RouteLabelingTasksTokenTarget(Protocol):
    """Where route_labeling_tasks_token hands each record."""

    async def apply(self, record: RouteLabelingTasksTokenRecord) -> None: ...


class RouteLabelingTasksTokenCohortLifecycle:
    """Writes records to acme.analytics.v1.CohortLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_cohort_lifecycle_service_pb2_grpc.CohortLifecycleServiceStub(channel)

    async def apply(self, record: RouteLabelingTasksTokenRecord) -> None:
        await self.stub.SuspendCohort(
            analytics_v1_cohort_lifecycle_service_pb2.SuspendCohortRequest(
                details=analytics_v1_cohort_lifecycle_service_pb2.SuspendCohortRequest.Details(
                    reason_code=record.next_page_token,
                ),
            ),
            timeout=5,
        )


class RouteLabelingTasksTokenLineageNodeCalculation:
    """Writes records to acme.lineage.v1.LineageNodeCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_calculation_service_pb2_grpc.LineageNodeCalculationServiceStub(channel)

    async def apply(self, record: RouteLabelingTasksTokenRecord) -> None:
        await self.stub.QuoteLineageNode(
            lineage_v1_lineage_node_calculation_service_pb2.QuoteLineageNodeRequest(
                lineage_node=lineage_v1_lineage_pb2.LineageNode(
                    lineage_node_id=record.status,
                    parent_id=record.next_page_token,
                ),
                details=lineage_v1_lineage_node_calculation_service_pb2.QuoteLineageNodeRequest.Details(
                    currency_code=record.correlation_id,
                ),
            ),
            timeout=5,
        )


class RouteLabelingTasksTokenFeatureValueWorkflow:
    """Passes records to acme.featurestore.v1.FeatureValueWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_workflow_service_pb2_grpc.FeatureValueWorkflowServiceStub(channel)

    async def apply(self, record: RouteLabelingTasksTokenRecord) -> None:
        await self.stub.CancelFeatureValueWorkflow(
            featurestore_v1_feature_value_workflow_service_pb2.CancelFeatureValueWorkflowRequest(
                feature_value=featurestore_v1_featurestore_pb2.FeatureValue(kind=record.status),
                details=featurestore_v1_feature_value_workflow_service_pb2.CancelFeatureValueWorkflowRequest.Details(
                    initiated_by=record.correlation_id,
                ),
            ),
            timeout=5,
        )


class RouteLabelingTasksTokenLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def apply(self, record: RouteLabelingTasksTokenRecord) -> None:
        log.info("no sink for record %s", record.next_page_token)


async def route_labeling_tasks_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.LabelingTaskQueryService/FindLabelingTasks and hands what it keeps to the sink of its
    kind.
    """
    origin = labeling_v1_labeling_task_query_service_pb2_grpc.LabelingTaskQueryServiceStub(channel)
    response = await origin.FindLabelingTasks(
        labeling_v1_labeling_task_query_service_pb2.FindLabelingTasksRequest(order_by="nightly-route-labeling-tasks-token"),
        timeout=5,
    )
    entry = RouteLabelingTasksTokenRecord(
        next_page_token=response.page_info.next_page_token,
        correlation_id=response.result.correlation_id,
        status=response.result.status,
    )
    await deliver_route_labeling_tasks_token(channel, "cohort-lifecycle", entry)


async def deliver_route_labeling_tasks_token(
    channel: grpc.aio.Channel,
    kind: str,
    record: RouteLabelingTasksTokenRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: RouteLabelingTasksTokenTarget
    match kind:
        case "cohort-lifecycle":
            sink = RouteLabelingTasksTokenCohortLifecycle(channel)
        case "lineage-node-calculation":
            sink = RouteLabelingTasksTokenLineageNodeCalculation(channel)
        case "feature-value-workflow":
            sink = RouteLabelingTasksTokenFeatureValueWorkflow(channel)
        case _:
            sink = RouteLabelingTasksTokenLogOnly()
    await sink.apply(record)
