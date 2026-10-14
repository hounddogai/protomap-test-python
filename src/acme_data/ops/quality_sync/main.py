"""Command quality-sync syncs quality's records between the services that hold them."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import grpc

from acme_data.ops.quality_sync.push_entity_id import push_entity_id
from acme_data.ops.quality_sync.settle_cohort_id import settle_cohort_id
from acme_data.ops.quality_sync.push_cohort_message import push_cohort_message
from acme_data.ops.quality_sync.relay_metric_series_code import relay_metric_series_code
from acme_data.ops.quality_sync.push_registered_model_message import push_registered_model_message
from acme_data.ops.quality_sync.backfill_dashboard_rules_notes import backfill_dashboard_rules_notes
from acme_data.ops.quality_sync.copy_lineage_node_name import copy_lineage_node_name
from acme_data.ops.quality_sync.relay_supplier_id import relay_supplier_id
from acme_data.ops.quality_sync.push_lineage_node_report_message import push_lineage_node_report_message
from acme_data.ops.quality_sync.mirror_detector_workflow_status import mirror_detector_workflow_status
from acme_data.ops.quality_sync.copy_return_requests_status import copy_return_requests_status
from acme_data.ops.quality_sync.settle_appointments_status import settle_appointments_status
from acme_data.ops.quality_sync.export_forecast_model_workflow_id import export_forecast_model_workflow_id
from acme_data.ops.quality_sync.route_lineage_edge_status import route_lineage_edge_status
from acme_data.ops.quality_sync.route_care_plan_rates_status import route_care_plan_rates_status
from acme_data.ops.quality_sync.export_registered_model_status import export_registered_model_status
from acme_data.ops.quality_sync.push_feature_value_report_id import push_feature_value_report_id
from acme_data.ops.quality_sync.carry_webhook_endpoint_code import carry_webhook_endpoint_code
from acme_data.ops.quality_sync.settle_appointment_title import settle_appointment_title
from acme_data.ops.quality_sync.sync_labeling_task_approval_message import sync_labeling_task_approval_message
from acme_data.ops.quality_sync.settle_data_share_source_status import settle_data_share_source_status
from acme_data.ops.quality_sync.hand_off_lineage_edge_report_status import hand_off_lineage_edge_report_status
from acme_data.ops.quality_sync.forward_patient_home_subject import forward_patient_home_subject
from acme_data.ops.quality_sync.settle_pending_datasets_token import settle_pending_datasets_token
from acme_data.ops.quality_sync.replay_driver_id import replay_driver_id
from acme_data.ops.quality_sync.propagate_compliance_cases_id import propagate_compliance_cases_id
from acme_data.ops.quality_sync.copy_pipeline_step_status import copy_pipeline_step_status
from acme_data.ops.quality_sync.replay_household_id import replay_household_id
from acme_data.ops.quality_sync.sync_users_message import sync_users_message

log = logging.getLogger(__name__)


async def run(mesh: str, tenant: str) -> int:
    """Runs every job of the program once and returns how many failed."""
    failed = 0
    log.info("quality-sync starts for %s", tenant)
    async with grpc.aio.insecure_channel(mesh) as channel:
        try:
            await push_entity_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push entity id failed: %s", error)
            failed += 1
        try:
            await settle_cohort_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle cohort id failed: %s", error)
            failed += 1
        try:
            await push_cohort_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push cohort message failed: %s", error)
            failed += 1
        try:
            await relay_metric_series_code(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay metric series code failed: %s", error)
            failed += 1
        try:
            await push_registered_model_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push registered model message failed: %s", error)
            failed += 1
        try:
            await backfill_dashboard_rules_notes(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill dashboard rules notes failed: %s", error)
            failed += 1
        try:
            await copy_lineage_node_name(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy lineage node name failed: %s", error)
            failed += 1
        try:
            await relay_supplier_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay supplier id failed: %s", error)
            failed += 1
        try:
            await push_lineage_node_report_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push lineage node report message failed: %s", error)
            failed += 1
        try:
            await mirror_detector_workflow_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror detector workflow status failed: %s", error)
            failed += 1
        try:
            await copy_return_requests_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy return requests status failed: %s", error)
            failed += 1
        try:
            await settle_appointments_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle appointments status failed: %s", error)
            failed += 1
        try:
            await export_forecast_model_workflow_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export forecast model workflow id failed: %s", error)
            failed += 1
        try:
            await route_lineage_edge_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route lineage edge status failed: %s", error)
            failed += 1
        try:
            await route_care_plan_rates_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route care plan rates status failed: %s", error)
            failed += 1
        try:
            await export_registered_model_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export registered model status failed: %s", error)
            failed += 1
        try:
            await push_feature_value_report_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push feature value report id failed: %s", error)
            failed += 1
        try:
            await carry_webhook_endpoint_code(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry webhook endpoint code failed: %s", error)
            failed += 1
        try:
            await settle_appointment_title(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle appointment title failed: %s", error)
            failed += 1
        try:
            await sync_labeling_task_approval_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync labeling task approval message failed: %s", error)
            failed += 1
        try:
            await settle_data_share_source_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle data share source status failed: %s", error)
            failed += 1
        try:
            await hand_off_lineage_edge_report_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off lineage edge report status failed: %s", error)
            failed += 1
        try:
            await forward_patient_home_subject(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward patient home subject failed: %s", error)
            failed += 1
        try:
            await settle_pending_datasets_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle pending datasets token failed: %s", error)
            failed += 1
        try:
            await replay_driver_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay driver id failed: %s", error)
            failed += 1
        try:
            await propagate_compliance_cases_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate compliance cases id failed: %s", error)
            failed += 1
        try:
            await copy_pipeline_step_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy pipeline step status failed: %s", error)
            failed += 1
        try:
            await replay_household_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay household id failed: %s", error)
            failed += 1
        try:
            await sync_users_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync users message failed: %s", error)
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
