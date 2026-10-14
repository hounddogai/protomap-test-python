"""Command semantic-auditor auditors semantic's records between the services that hold them."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import grpc

from acme_data.ops.semantic_auditor.route_feature_value_workflows_status import route_feature_value_workflows_status
from acme_data.ops.semantic_auditor.settle_annotation_workflows_status import settle_annotation_workflows_status
from acme_data.ops.semantic_auditor.copy_analytics_event_id import copy_analytics_event_id
from acme_data.ops.semantic_auditor.mirror_driver_code import mirror_driver_code
from acme_data.ops.semantic_auditor.relay_deployment_message import relay_deployment_message
from acme_data.ops.semantic_auditor.push_model_version_workflow_status import push_model_version_workflow_status
from acme_data.ops.semantic_auditor.export_forecast_model_workflow_id import export_forecast_model_workflow_id
from acme_data.ops.semantic_auditor.mirror_labeling_tasks_message import mirror_labeling_tasks_message
from acme_data.ops.semantic_auditor.export_model_versions_status import export_model_versions_status
from acme_data.ops.semantic_auditor.hand_off_consent_record_report_uri import hand_off_consent_record_report_uri
from acme_data.ops.semantic_auditor.export_shipments_message import export_shipments_message
from acme_data.ops.semantic_auditor.push_recommendation_set_workflow_message import (
    push_recommendation_set_workflow_message,
)
from acme_data.ops.semantic_auditor.export_recommendation_set_workflows_token import (
    export_recommendation_set_workflows_token,
)
from acme_data.ops.semantic_auditor.relay_driver_homes_message import relay_driver_homes_message
from acme_data.ops.semantic_auditor.settle_seat_map_id import settle_seat_map_id
from acme_data.ops.semantic_auditor.route_forums_status import route_forums_status
from acme_data.ops.semantic_auditor.mirror_anomaly_feedback_decision_id import mirror_anomaly_feedback_decision_id
from acme_data.ops.semantic_auditor.hand_off_workspace_source_message import hand_off_workspace_source_message
from acme_data.ops.semantic_auditor.relay_preference_import_status import relay_preference_import_status
from acme_data.ops.semantic_auditor.route_audit_event_status import route_audit_event_status
from acme_data.ops.semantic_auditor.hand_off_registered_model_status import hand_off_registered_model_status
from acme_data.ops.semantic_auditor.export_customer_segment_description import export_customer_segment_description
from acme_data.ops.semantic_auditor.backfill_audit_events_token import backfill_audit_events_token
from acme_data.ops.semantic_auditor.push_carts_id import push_carts_id

log = logging.getLogger(__name__)


async def run(mesh: str, tenant: str) -> int:
    """Runs every job of the program once and returns how many failed."""
    failed = 0
    log.info("semantic-auditor starts for %s", tenant)
    async with grpc.aio.insecure_channel(mesh) as channel:
        try:
            await route_feature_value_workflows_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route feature value workflows status failed: %s", error)
            failed += 1
        try:
            await settle_annotation_workflows_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle annotation workflows status failed: %s", error)
            failed += 1
        try:
            await copy_analytics_event_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy analytics event id failed: %s", error)
            failed += 1
        try:
            await mirror_driver_code(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror driver code failed: %s", error)
            failed += 1
        try:
            await relay_deployment_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay deployment message failed: %s", error)
            failed += 1
        try:
            await push_model_version_workflow_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push model version workflow status failed: %s", error)
            failed += 1
        try:
            await export_forecast_model_workflow_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export forecast model workflow id failed: %s", error)
            failed += 1
        try:
            await mirror_labeling_tasks_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror labeling tasks message failed: %s", error)
            failed += 1
        try:
            await export_model_versions_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export model versions status failed: %s", error)
            failed += 1
        try:
            await hand_off_consent_record_report_uri(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off consent record report uri failed: %s", error)
            failed += 1
        try:
            await export_shipments_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export shipments message failed: %s", error)
            failed += 1
        try:
            await push_recommendation_set_workflow_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push recommendation set workflow message failed: %s", error)
            failed += 1
        try:
            await export_recommendation_set_workflows_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export recommendation set workflows token failed: %s", error)
            failed += 1
        try:
            await relay_driver_homes_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay driver homes message failed: %s", error)
            failed += 1
        try:
            await settle_seat_map_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle seat map id failed: %s", error)
            failed += 1
        try:
            await route_forums_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route forums status failed: %s", error)
            failed += 1
        try:
            await mirror_anomaly_feedback_decision_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror anomaly feedback decision id failed: %s", error)
            failed += 1
        try:
            await hand_off_workspace_source_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off workspace source message failed: %s", error)
            failed += 1
        try:
            await relay_preference_import_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay preference import status failed: %s", error)
            failed += 1
        try:
            await route_audit_event_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route audit event status failed: %s", error)
            failed += 1
        try:
            await hand_off_registered_model_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off registered model status failed: %s", error)
            failed += 1
        try:
            await export_customer_segment_description(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export customer segment description failed: %s", error)
            failed += 1
        try:
            await backfill_audit_events_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill audit events token failed: %s", error)
            failed += 1
        try:
            await push_carts_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push carts id failed: %s", error)
            failed += 1
    return failed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", default=os.environ.get("ACME_MESH", "127.0.0.1:15001"))
    parser.add_argument("--tenant", required=True)
    args = parser.parse_args()
    raise SystemExit(1 if asyncio.run(run(args.mesh, args.tenant)) else 0)


if __name__ == "__main__":
    main()
