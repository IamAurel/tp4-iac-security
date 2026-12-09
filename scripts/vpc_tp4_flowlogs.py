#!/usr/bin/env python3

import argparse
import json
import sys

import boto3
from botocore.exceptions import ClientError
from troposphere import Output, Ref, Sub, Tags
from troposphere import ec2
from vpc_tp4 import REGION, STACK_NAME, build_template

# Template de la question 1

BUCKET_NAME = "polystudents3-aurelien"   # bucket de la question 2
KMS_ALIAS = "alias/polystudent-kms1"


def build_flowlog_template():
    t = build_template()

    # VPC flow log : uniquement les paquets rejetes, vers S3
    flow_log = t.add_resource(ec2.FlowLog(
        "VPCFlowLogRejected",
        ResourceId=Ref(t.resources["VPC"]),
        ResourceType="VPC",
        TrafficType="REJECT",
        LogDestinationType="s3",
        LogDestination=f"arn:aws:s3:::{BUCKET_NAME}",
        MaxAggregationInterval=60,   # agregation de 1 minute (au lieu de 10)
        Tags=Tags(Name=Sub("${EnvironmentName} Flow Logs (REJECT)")),
    ))
    t.add_output(Output(
        "FlowLogId", Description="VPC flow log (rejected packets) sent to S3", Value=Ref(flow_log)))
    return t


def allow_log_delivery_on_key():
    kms = boto3.client("kms", region_name=REGION)
    key_id = kms.describe_key(KeyId=KMS_ALIAS)["KeyMetadata"]["KeyId"]
    policy = json.loads(kms.get_key_policy(KeyId=key_id, PolicyName="default")["Policy"])
    sid = "AllowVPCFlowLogsDelivery"
    if any(s.get("Sid") == sid for s in policy["Statement"]):
        print("La politique de la cle autorise deja la livraison des flow logs.")
        return
    policy["Statement"].append({
        "Sid": sid,
        "Effect": "Allow",
        "Principal": {"Service": "delivery.logs.amazonaws.com"},
        "Action": ["kms:Encrypt", "kms:Decrypt", "kms:ReEncrypt*",
                   "kms:GenerateDataKey*", "kms:DescribeKey"],
        "Resource": "*",
    })
    kms.put_key_policy(KeyId=key_id, PolicyName="default", Policy=json.dumps(policy))
    print("Politique de la cle KMS mise a jour (livraison des flow logs autorisee).")


def verify():
    cfn = boto3.client("cloudformation", region_name=REGION)
    ec2c = boto3.client("ec2", region_name=REGION)
    vpc_id = cfn.describe_stack_resource(
        StackName=STACK_NAME, LogicalResourceId="VPC")["StackResourceDetail"]["PhysicalResourceId"]
    print(f"\nFlow logs du VPC {vpc_id} :")
    try:
        logs = ec2c.describe_flow_logs(
            Filters=[{"Name": "resource-id", "Values": [vpc_id]}])["FlowLogs"]
    except ClientError as e:
        print(f"  non verifie ({e.response['Error']['Code']})")
        return
    for fl in logs:
        print(f"  FlowLogId         : {fl['FlowLogId']}")
        print(f"  TrafficType       : {fl['TrafficType']}")
        print(f"  LogDestinationType: {fl['LogDestinationType']}")
        print(f"  LogDestination    : {fl['LogDestination']}")
        print(f"  FlowLogStatus     : {fl['FlowLogStatus']}")
        print(f"  DeliverLogsStatus : {fl.get('DeliverLogsStatus', '-')}")


def update_stack(template_json):
    cfn = boto3.client("cloudformation", region_name=REGION)
    try:
        cfn.update_stack(StackName=STACK_NAME, TemplateBody=template_json)
    except ClientError as e:
        if "No updates are to be performed" in e.response["Error"]["Message"]:
            print("La pile contient deja les flow logs (aucune modification).")
            verify()
            return
        raise
    print("Mise a jour de la pile en cours...")
    cfn.get_waiter("stack_update_complete").wait(StackName=STACK_NAME)
    print("Pile mise a jour.")
    verify()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--allow-kms", action="store_true",
                        help="ajoute a la cle KMS l'autorisation de livraison des flow logs")
    parser.add_argument("--template-only", action="store_true")
    args = parser.parse_args()

    if args.allow_kms:
        allow_log_delivery_on_key()

    body = build_flowlog_template().to_json()
    with open("vpc_flowlogs.json", "w") as f:
        f.write(body)
    print("Template ecrit dans vpc_flowlogs.json")
    if not args.template_only:
        update_stack(body)
