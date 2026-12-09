#!/usr/bin/env python3

import argparse
import json
import sys
import time

import boto3
from botocore.exceptions import ClientError, WaiterError
from troposphere import Output, Ref, s3

# Template de la question 2
from s3_tp4 import REGION, STACK_NAME, BUCKET_NAME, get_kms_arn, build_template

BACKUP_BUCKET_NAME = "polystudents3-back-aurelien"
ROLE_NAME = "LabRole"


def get_role_arn():
    iam = boto3.client("iam", region_name=REGION)
    try:
        return iam.get_role(RoleName=ROLE_NAME)["Role"]["Arn"]
    except ClientError as e:
        sys.exit(f"Role {ROLE_NAME} introuvable ({e.response['Error']['Code']}).")


def build_replication_template(kms_arn, role_arn):
    t = build_template(kms_arn)

    back = t.add_resource(s3.Bucket(
        "S3BucketBack",
        DeletionPolicy="Retain",
        BucketName=BACKUP_BUCKET_NAME,
        AccessControl="Private",
        PublicAccessBlockConfiguration=s3.PublicAccessBlockConfiguration(
            BlockPublicAcls=True,
            BlockPublicPolicy=True,
            IgnorePublicAcls=True,
            RestrictPublicBuckets=True,
        ),
        BucketEncryption=s3.BucketEncryption(
            ServerSideEncryptionConfiguration=[
                s3.ServerSideEncryptionRule(
                    ServerSideEncryptionByDefault=s3.ServerSideEncryptionByDefault(
                        SSEAlgorithm="aws:kms",
                        KMSMasterKeyID=kms_arn,
                    )
                )
            ]
        ),
        VersioningConfiguration=s3.VersioningConfiguration(Status="Enabled"),
    ))
    t.add_output(Output("S3BucketBack", Description="Backup bucket (replica)",
                        Value=Ref(back)))

    # Replication ajoutee au bucket source (injection dans le dictionnaire)
    d = t.to_dict()
    d["Resources"]["S3Bucket"]["Properties"]["ReplicationConfiguration"] = {
        "Role": role_arn,
        "Rules": [{
            "Id": "ReplicateAllToBackup",
            "Status": "Enabled",
            "Priority": 1,
            "Filter": {"Prefix": ""},
            "DeleteMarkerReplication": {"Status": "Enabled"},
            "SourceSelectionCriteria": {
                "SseKmsEncryptedObjects": {"Status": "Enabled"}
            },
            "Destination": {
                "Bucket": {"Fn::GetAtt": ["S3BucketBack", "Arn"]},
                "EncryptionConfiguration": {"ReplicaKmsKeyID": kms_arn},
            },
        }],
    }
    return json.dumps(d, indent=4)


def verify():
    client = boto3.client("s3", region_name=REGION)
    print(f"\nVerification de la replication de {BUCKET_NAME} :")
    try:
        conf = client.get_bucket_replication(Bucket=BUCKET_NAME)["ReplicationConfiguration"]
        print(f"  Role        : {conf['Role']}")
        for r in conf["Rules"]:
            print(f"  Regle       : {r['ID']} ({r['Status']}) -> {r['Destination']['Bucket']}")
    except ClientError as e:
        print(f"  non verifie ({e.response['Error']['Code']})")
        return

    # Objet de test : depose dans la source, attendu dans la destination
    key = f"test-replication-{int(time.time())}.txt"
    client.put_object(Bucket=BUCKET_NAME, Key=key, Body=b"test de replication")
    print(f"  Objet de test {key} depose dans {BUCKET_NAME}")
    for _ in range(18):  # jusqu'a 3 minutes
        time.sleep(10)
        try:
            src = client.head_object(Bucket=BUCKET_NAME, Key=key)
            dst = client.head_object(Bucket=BACKUP_BUCKET_NAME, Key=key)
            print(f"  Source      : ReplicationStatus = {src.get('ReplicationStatus')}")
            print(f"  Destination : ReplicationStatus = {dst.get('ReplicationStatus')}")
            print(f"  Objet replique dans {BACKUP_BUCKET_NAME}")
            return
        except ClientError:
            print("  en attente de la replication...")
    print("  objet pas encore replique (verifier la console)")


def update_stack(template_json):
    cfn = boto3.client("cloudformation", region_name=REGION)
    try:
        cfn.update_stack(StackName=STACK_NAME, TemplateBody=template_json)
    except ClientError as e:
        if "No updates are to be performed" in e.response["Error"]["Message"]:
            print("La pile contient deja la replication (aucune modification).")
            verify()
            return
        raise
    print("Mise a jour de la pile en cours...")
    try:
        cfn.get_waiter("stack_update_complete").wait(StackName=STACK_NAME)
    except WaiterError:
        print("\nEchec de la mise a jour. Evenements en erreur :")
        for ev in cfn.describe_stack_events(StackName=STACK_NAME)["StackEvents"][:30]:
            if "FAILED" in ev["ResourceStatus"]:
                print(f"  {ev['LogicalResourceId']}: {ev.get('ResourceStatusReason', '')}")
        sys.exit(1)
    print("Pile mise a jour.")
    verify()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--kms-arn", help="ARN de la cle KMS polystudent-kms1")
    parser.add_argument("--template-only", action="store_true")
    args = parser.parse_args()

    body = build_replication_template(get_kms_arn(args.kms_arn), get_role_arn())
    with open("s3_replication.json", "w") as f:
        f.write(body)
    print("Template ecrit dans s3_replication.json")
    if not args.template_only:
        update_stack(body)
