#!/usr/bin/env python3

import argparse
import json
import sys
import time

import boto3
from botocore.exceptions import ClientError, WaiterError

# Template de la question 3.3.1 (bucket + replication)
from s3_tp4_replication import (REGION, STACK_NAME, BUCKET_NAME,
                                build_replication_template,
                                get_kms_arn, get_role_arn)

TRAIL_NAME = "polystudents3-aurelien-trail"
TRAIL_BUCKET_NAME = "polystudents3-trail-aurelien"


def build_cloudtrail_template(kms_arn, role_arn):
    d = json.loads(build_replication_template(kms_arn, role_arn))
    res = d["Resources"]

    # Bucket de journaux
    res["TrailBucket"] = {
        "Type": "AWS::S3::Bucket",
        "DeletionPolicy": "Retain",
        "Properties": {
            "BucketName": TRAIL_BUCKET_NAME,
            "AccessControl": "Private",
            "PublicAccessBlockConfiguration": {
                "BlockPublicAcls": True,
                "BlockPublicPolicy": True,
                "IgnorePublicAcls": True,
                "RestrictPublicBuckets": True,
            },
            "BucketEncryption": {
                "ServerSideEncryptionConfiguration": [{
                    "ServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}
                }]
            },
        },
    }

    # Politique : CloudTrail peut lire l'ACL et ecrire les journaux
    trail_arn = {"Fn::Sub": "arn:aws:cloudtrail:${AWS::Region}:${AWS::AccountId}:trail/" + TRAIL_NAME}
    res["TrailBucketPolicy"] = {
        "Type": "AWS::S3::BucketPolicy",
        "Properties": {
            "Bucket": {"Ref": "TrailBucket"},
            "PolicyDocument": {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Sid": "AWSCloudTrailAclCheck",
                        "Effect": "Allow",
                        "Principal": {"Service": "cloudtrail.amazonaws.com"},
                        "Action": "s3:GetBucketAcl",
                        "Resource": f"arn:aws:s3:::{TRAIL_BUCKET_NAME}",
                        "Condition": {"StringEquals": {"aws:SourceArn": trail_arn}},
                    },
                    {
                        "Sid": "AWSCloudTrailWrite",
                        "Effect": "Allow",
                        "Principal": {"Service": "cloudtrail.amazonaws.com"},
                        "Action": "s3:PutObject",
                        "Resource": {"Fn::Sub": f"arn:aws:s3:::{TRAIL_BUCKET_NAME}/AWSLogs/${{AWS::AccountId}}/*"},
                        "Condition": {"StringEquals": {
                            "s3:x-amz-acl": "bucket-owner-full-control",
                            "aws:SourceArn": trail_arn,
                        }},
                    },
                ],
            },
        },
    }

    # Trail : data events S3 en ecriture (modification / suppression) sur le bucket
    res["S3Trail"] = {
        "Type": "AWS::CloudTrail::Trail",
        "DependsOn": "TrailBucketPolicy",
        "Properties": {
            "TrailName": TRAIL_NAME,
            "S3BucketName": {"Ref": "TrailBucket"},
            "IsLogging": True,
            "IsMultiRegionTrail": False,
            "IncludeGlobalServiceEvents": False,
            "EventSelectors": [{
                "ReadWriteType": "WriteOnly",
                "IncludeManagementEvents": False,
                "DataResources": [{
                    "Type": "AWS::S3::Object",
                    "Values": [f"arn:aws:s3:::{BUCKET_NAME}/"],
                }],
            }],
        },
    }

    d["Outputs"]["TrailName"] = {
        "Description": "CloudTrail trail (object write/delete events)",
        "Value": {"Ref": "S3Trail"},
    }
    return json.dumps(d, indent=4)


def verify(wait_logs):
    ct = boto3.client("cloudtrail", region_name=REGION)
    s3c = boto3.client("s3", region_name=REGION)

    print(f"\nVerification du trail {TRAIL_NAME} :")
    try:
        trail = ct.describe_trails(trailNameList=[TRAIL_NAME])["trailList"][0]
        print(f"  Bucket de journaux : {trail['S3BucketName']}")
        status = ct.get_trail_status(Name=TRAIL_NAME)
        print(f"  IsLogging          : {status['IsLogging']}")
        sel = ct.get_event_selectors(TrailName=TRAIL_NAME)["EventSelectors"][0]
        print(f"  ReadWriteType      : {sel['ReadWriteType']}")
        print(f"  DataResources      : {sel['DataResources']}")
    except (ClientError, IndexError) as e:
        print(f"  non verifie ({e})")
        return

    # Activite de test : modification puis suppression d'un objet
    key = f"test-cloudtrail-{int(time.time())}.txt"
    s3c.put_object(Bucket=BUCKET_NAME, Key=key, Body=b"test cloudtrail")
    s3c.put_object(Bucket=BUCKET_NAME, Key=key, Body=b"test cloudtrail (modifie)")
    s3c.delete_object(Bucket=BUCKET_NAME, Key=key)
    print(f"  Objet {key} : 2 PutObject + 1 DeleteObject sur {BUCKET_NAME}")

    if not wait_logs:
        print(f"  Les journaux arrivent dans s3://{TRAIL_BUCKET_NAME}/AWSLogs/ "
              "sous quelques minutes (option --wait-logs pour attendre).")
        return

    for _ in range(30):  # jusqu'a 15 minutes
        time.sleep(30)
        try:
            objs = s3c.list_objects_v2(Bucket=TRAIL_BUCKET_NAME, Prefix="AWSLogs/").get("Contents", [])
        except ClientError:
            objs = []
        logs = [o["Key"] for o in objs if o["Key"].endswith(".json.gz")]
        if logs:
            print(f"  {len(logs)} fichier(s) de journaux livre(s) :")
            for k in logs[:5]:
                print(f"    {k}")
            return
        print("  en attente de la livraison des journaux...")
    print("  pas encore de journaux (verifier la console plus tard)")


def update_stack(template_json, wait_logs):
    cfn = boto3.client("cloudformation", region_name=REGION)
    try:
        cfn.update_stack(StackName=STACK_NAME, TemplateBody=template_json)
    except ClientError as e:
        if "No updates are to be performed" in e.response["Error"]["Message"]:
            print("La pile contient deja CloudTrail (aucune modification).")
            verify(wait_logs)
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
    verify(wait_logs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--kms-arn", help="ARN de la cle KMS polystudent-kms1")
    parser.add_argument("--template-only", action="store_true")
    parser.add_argument("--wait-logs", action="store_true",
                        help="attend l'arrivee des premiers journaux dans le bucket")
    args = parser.parse_args()

    body = build_cloudtrail_template(get_kms_arn(args.kms_arn), get_role_arn())
    with open("s3_cloudtrail.json", "w") as f:
        f.write(body)
    print("Template ecrit dans s3_cloudtrail.json")
    if not args.template_only:
        update_stack(body, args.wait_logs)
