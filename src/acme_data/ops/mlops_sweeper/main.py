"""Command mlops-sweeper sweepers mlops's records between the services that hold them."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import grpc

from acme_data.ops.mlops_sweeper.route_metric_alert_name import route_metric_alert_name
from acme_data.ops.mlops_sweeper.replay_deployment_approval_status_message import (
    replay_deployment_approval_status_message,
)
from acme_data.ops.mlops_sweeper.replay_pipeline_run_workflow_message import replay_pipeline_run_workflow_message
from acme_data.ops.mlops_sweeper.forward_notebook_source_message import forward_notebook_source_message
from acme_data.ops.mlops_sweeper.mirror_model_version_options_id import mirror_model_version_options_id
from acme_data.ops.mlops_sweeper.carry_data_schema_rules_id import carry_data_schema_rules_id
from acme_data.ops.mlops_sweeper.push_preference_report_status import push_preference_report_status
from acme_data.ops.mlops_sweeper.sync_pipeline_step_rates_id import sync_pipeline_step_rates_id
from acme_data.ops.mlops_sweeper.settle_onboarding_plan_id import settle_onboarding_plan_id
from acme_data.ops.mlops_sweeper.mirror_get_feature_views_id import mirror_get_feature_views_id
from acme_data.ops.mlops_sweeper.copy_lineage_edges_status import copy_lineage_edges_status
from acme_data.ops.mlops_sweeper.route_billing_account_code import route_billing_account_code
from acme_data.ops.mlops_sweeper.route_document_number import route_document_number
from acme_data.ops.mlops_sweeper.push_registered_model_id import push_registered_model_id
from acme_data.ops.mlops_sweeper.push_feature_value_import_message import push_feature_value_import_message
from acme_data.ops.mlops_sweeper.sync_delivery_notes import sync_delivery_notes
from acme_data.ops.mlops_sweeper.sync_anomaly_status import sync_anomaly_status
from acme_data.ops.mlops_sweeper.hand_off_appointment_id import hand_off_appointment_id
from acme_data.ops.mlops_sweeper.export_pipeline_id import export_pipeline_id
from acme_data.ops.mlops_sweeper.relay_webhook_endpoint_status import relay_webhook_endpoint_status
from acme_data.ops.mlops_sweeper.export_datasets_token import export_datasets_token
from acme_data.ops.mlops_sweeper.propagate_work_order_id import propagate_work_order_id
from acme_data.ops.mlops_sweeper.copy_feature_views_message import copy_feature_views_message
from acme_data.ops.mlops_sweeper.export_dashboard_export_id import export_dashboard_export_id
from acme_data.ops.mlops_sweeper.copy_consent_record_approval_id import copy_consent_record_approval_id

log = logging.getLogger(__name__)


async def run(mesh: str, tenant: str) -> int:
    """Runs every job of the program once and returns how many failed."""
    failed = 0
    log.info("mlops-sweeper starts for %s", tenant)
    async with grpc.aio.insecure_channel(mesh) as channel:
        try:
            await route_metric_alert_name(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route metric alert name failed: %s", error)
            failed += 1
        try:
            await replay_deployment_approval_status_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay deployment approval status message failed: %s", error)
            failed += 1
        try:
            await replay_pipeline_run_workflow_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay pipeline run workflow message failed: %s", error)
            failed += 1
        try:
            await forward_notebook_source_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward notebook source message failed: %s", error)
            failed += 1
        try:
            await mirror_model_version_options_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror model version options id failed: %s", error)
            failed += 1
        try:
            await carry_data_schema_rules_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry data schema rules id failed: %s", error)
            failed += 1
        try:
            await push_preference_report_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push preference report status failed: %s", error)
            failed += 1
        try:
            await sync_pipeline_step_rates_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync pipeline step rates id failed: %s", error)
            failed += 1
        try:
            await settle_onboarding_plan_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle onboarding plan id failed: %s", error)
            failed += 1
        try:
            await mirror_get_feature_views_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror get feature views id failed: %s", error)
            failed += 1
        try:
            await copy_lineage_edges_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy lineage edges status failed: %s", error)
            failed += 1
        try:
            await route_billing_account_code(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route billing account code failed: %s", error)
            failed += 1
        try:
            await route_document_number(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route document number failed: %s", error)
            failed += 1
        try:
            await push_registered_model_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push registered model id failed: %s", error)
            failed += 1
        try:
            await push_feature_value_import_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push feature value import message failed: %s", error)
            failed += 1
        try:
            await sync_delivery_notes(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync delivery notes failed: %s", error)
            failed += 1
        try:
            await sync_anomaly_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync anomaly status failed: %s", error)
            failed += 1
        try:
            await hand_off_appointment_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off appointment id failed: %s", error)
            failed += 1
        try:
            await export_pipeline_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export pipeline id failed: %s", error)
            failed += 1
        try:
            await relay_webhook_endpoint_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay webhook endpoint status failed: %s", error)
            failed += 1
        try:
            await export_datasets_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export datasets token failed: %s", error)
            failed += 1
        try:
            await propagate_work_order_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate work order id failed: %s", error)
            failed += 1
        try:
            await copy_feature_views_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy feature views message failed: %s", error)
            failed += 1
        try:
            await export_dashboard_export_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export dashboard export id failed: %s", error)
            failed += 1
        try:
            await copy_consent_record_approval_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy consent record approval id failed: %s", error)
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
