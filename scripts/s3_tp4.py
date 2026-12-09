#!/usr/bin/env python3

import argparse
import sys

import boto3
from botocore.exceptions import ClientError
from troposphere import Output, Ref, Template
from troposphere import s3

REGION = "us-east-1"
STACK_NAME = "polystudents3-aurelien-stack"
BUCKET_NAME = "polystudents3-aurelien"
KMS_ALIAS = "alias/polystudent-kms1"


def get_kms_arn(cli_arn):
    if cli_arn:
        return cli_arn
    kms = boto3.client("kms", region_name=REGION)
    try:
        return kms.describe_key(KeyId=KMS_ALIAS)["KeyMetadata"]["Arn"]
    except ClientError as e:
        sys.exit(
            f"Cle KMS '{KMS_ALIAS}' introuvable en {REGION} ({e.response['Error']['Code']}).\n"
            "Cree-la dans la console KMS (cle symetrique, alias polystudent-kms1) "
            "ou relance avec --kms-arn <ARN>."
        )


def build_template(kms_arn):
    t = Template()
    t.set_description("S3 bucket")

    # Bucket (Figure 11)
    bucket = t.add_resource(s3.Bucket(
        "S3Bucket",
        DeletionPolicy="Retain",
        BucketName=BUCKET_NAME,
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

    # Sortie
    t.add_output(Output("S3Bucket", Description="Bucket Created! ;)", Value=Ref(bucket)))
    return t


def verify():
    client = boto3.client("s3", region_name=REGION)
    checks = [
        ("Versioning", lambda: client.get_bucket_versioning(Bucket=BUCKET_NAME).get("Status")),
        ("Chiffrement", lambda: client.get_bucket_encryption(Bucket=BUCKET_NAME)
            ["ServerSideEncryptionConfiguration"]["Rules"][0]["ApplyServerSideEncryptionByDefault"]),
        ("Acces public bloque", lambda: client.get_public_access_block(Bucket=BUCKET_NAME)
            ["PublicAccessBlockConfiguration"]),
    ]
    print(f"\nVerification du bucket {BUCKET_NAME} :")
    for label, fn in checks:
        try:
            print(f"  {label:22}: {fn()}")
        except ClientError as e:
            print(f"  {label:22}: non verifie ({e.response['Error']['Code']})")


def deploy(template_json):
    cfn = boto3.client("cloudformation", region_name=REGION)
    cfn.create_stack(StackName=STACK_NAME, TemplateBody=template_json)
    print("Creation de la pile en cours...")
    cfn.get_waiter("stack_create_complete").wait(StackName=STACK_NAME)

    print("\nPile creee. Ressources :")
    for r in cfn.describe_stack_resources(StackName=STACK_NAME)["StackResources"]:
        print(f"  {r['LogicalResourceId']:20} {r['ResourceType']:20} {r['ResourceStatus']}")
    verify()


def delete():
    cfn = boto3.client("cloudformation", region_name=REGION)
    cfn.delete_stack(StackName=STACK_NAME)
    print("Suppression de la pile en cours...")
    cfn.get_waiter("stack_delete_complete").wait(StackName=STACK_NAME)
    print("Pile supprimee.")
    print(f"Attention : DeletionPolicy=Retain, le bucket {BUCKET_NAME} existe toujours.")
    print("Pour le supprimer, videz-le (y compris les versions) puis supprimez-le dans la console S3.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--kms-arn", help="ARN de la cle KMS polystudent-kms1")
    parser.add_argument("--template-only", action="store_true")
    parser.add_argument("--delete", action="store_true")
    args = parser.parse_args()

    if args.delete:
        delete()
    else:
        body = build_template(get_kms_arn(args.kms_arn)).to_json()
        with open("s3.json", "w") as f:
            f.write(body)
        print("Template ecrit dans s3.json")
        if not args.template_only:
            deploy(body)
