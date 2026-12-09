#!/usr/bin/env python3

import argparse
import os
import sys

import boto3
from botocore.exceptions import ClientError, WaiterError
from troposphere import Ref, Sub, Tags
from troposphere import cloudwatch, ec2

from vpc_tp4_flowlogs import REGION, STACK_NAME, build_flowlog_template

# Le nom de cette classe varie selon la version de troposphere
EbsBlockDevice = getattr(ec2, "EbsBlockDevice", None) or ec2.EBSBlockDevice

AMI_SSM_PARAM = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
INSTANCE_TYPE = "t2.micro"
KEY_NAME = "polystudent-keypair"
ROLE_NAME = "LabRole"
DEFAULT_PROFILE = "LabInstanceProfile"
THRESHOLD_PPS = 1000
PERIOD = 300

# (id logique, sous-reseau du template, libelle)
INSTANCES = [
    ("PublicInstance1", "PublicSubnet1", "Public Instance (AZ1)"),
    ("PublicInstance2", "PublicSubnet2", "Public Instance (AZ2)"),
    ("PrivateInstance1", "PrivateSubnet1", "Private Instance (AZ1)"),
    ("PrivateInstance2", "PrivateSubnet2", "Private Instance (AZ2)"),
]


def build_ec2_template(ami, key_name, profile):
    t = build_flowlog_template()
    sg = t.resources["IngressSecurityGroup"]

    for name, subnet, label in INSTANCES:
        instance = t.add_resource(ec2.Instance(
            name,
            ImageId=ami,
            InstanceType=INSTANCE_TYPE,
            KeyName=key_name,
            SubnetId=Ref(t.resources[subnet]),
            SecurityGroupIds=[Ref(sg)],
            IamInstanceProfile=profile,
            BlockDeviceMappings=[ec2.BlockDeviceMapping(
                DeviceName="/dev/xvda",
                Ebs=EbsBlockDevice(VolumeSize=8, VolumeType="gp3", DeleteOnTermination=True),
            )],
            Tags=Tags(Name=Sub("${EnvironmentName} " + label)),
        ))

        # Alarme CloudWatch : paquets entrants (moyenne en paquets/seconde)
        # NetworkPacketsIn = nombre de paquets recus pendant la periode.
        # Somme / duree de la periode = debit moyen en paquets/seconde.
        t.add_resource(cloudwatch.Alarm(
            f"{name}PacketsInAlarm",
            AlarmName=Sub("${EnvironmentName}-%s-packets-in" % name.lower()),
            AlarmDescription=f"Average ingress packets/sec above {THRESHOLD_PPS} on {label}",
            Metrics=[
                cloudwatch.MetricDataQuery(
                    Id="m1",
                    MetricStat=cloudwatch.MetricStat(
                        Metric=cloudwatch.Metric(
                            Namespace="AWS/EC2",
                            MetricName="NetworkPacketsIn",
                            Dimensions=[cloudwatch.MetricDimension(
                                Name="InstanceId", Value=Ref(instance))],
                        ),
                        Period=PERIOD,
                        Stat="Sum",
                    ),
                    ReturnData=False,
                ),
                cloudwatch.MetricDataQuery(
                    Id="e1",
                    Expression="m1/PERIOD(m1)",
                    Label="NetworkPacketsIn (packets/sec)",
                    ReturnData=True,
                ),
            ],
            ComparisonOperator="GreaterThanThreshold",
            Threshold=THRESHOLD_PPS,
            EvaluationPeriods=1,
            TreatMissingData="notBreaching",
        ))
    return t


def get_ami():
    ssm = boto3.client("ssm", region_name=REGION)
    try:
        return ssm.get_parameter(Name=AMI_SSM_PARAM)["Parameter"]["Value"]
    except ClientError as e:
        sys.exit(f"AMI introuvable ({e.response['Error']['Code']}). Relance avec --ami ami-xxxx.")


def get_instance_profile():
    iam = boto3.client("iam", region_name=REGION)
    try:
        profiles = iam.list_instance_profiles_for_role(RoleName=ROLE_NAME)["InstanceProfiles"]
        if profiles:
            return profiles[0]["InstanceProfileName"]
    except ClientError:
        pass
    print(f"Profil d'instance de {ROLE_NAME} non trouve, utilisation de {DEFAULT_PROFILE}.")
    return DEFAULT_PROFILE


def ensure_key_pair(name):
    client = boto3.client("ec2", region_name=REGION)
    try:
        client.describe_key_pairs(KeyNames=[name])
        print(f"Paire de cles {name} trouvee.")
    except ClientError as e:
        if e.response["Error"]["Code"] != "InvalidKeyPair.NotFound":
            raise
        material = client.create_key_pair(KeyName=name)["KeyMaterial"]
        path = f"{name}.pem"
        with open(path, "w") as f:
            f.write(material)
        os.chmod(path, 0o400)
        print(f"Paire de cles {name} creee en {REGION}, cle privee sauvegardee dans {path}.")


def verify():
    cfn = boto3.client("cloudformation", region_name=REGION)
    ec2c = boto3.client("ec2", region_name=REGION)
    cw = boto3.client("cloudwatch", region_name=REGION)

    resources = cfn.describe_stack_resources(StackName=STACK_NAME)["StackResources"]
    ids = [r["PhysicalResourceId"] for r in resources if r["ResourceType"] == "AWS::EC2::Instance"]
    alarms = [r["PhysicalResourceId"] for r in resources if r["ResourceType"] == "AWS::CloudWatch::Alarm"]

    print("\nInstances :")
    try:
        for res in ec2c.describe_instances(InstanceIds=ids)["Reservations"]:
            for i in res["Instances"]:
                name = next((t["Value"] for t in i.get("Tags", []) if t["Key"] == "Name"), "-")
                print(f"  {i['InstanceId']}  {i['State']['Name']:8} {name}")
                print(f"      sous-reseau : {i['SubnetId']}  IP publique : {i.get('PublicIpAddress', '-')}")
                print(f"      profil IAM  : {i.get('IamInstanceProfile', {}).get('Arn', '-')}")
    except ClientError as e:
        print(f"  non verifie ({e.response['Error']['Code']})")

    print("\nAlarmes CloudWatch :")
    try:
        for a in cw.describe_alarms(AlarmNames=alarms)["MetricAlarms"]:
            print(f"  {a['AlarmName']}")
            print(f"      etat : {a['StateValue']}  condition : {a['ComparisonOperator']} {a['Threshold']:.0f} paquets/s"
                  f"  (periode {PERIOD} s)")
    except ClientError as e:
        print(f"  non verifie ({e.response['Error']['Code']})")


def update_stack(template_json):
    cfn = boto3.client("cloudformation", region_name=REGION)
    try:
        cfn.update_stack(StackName=STACK_NAME, TemplateBody=template_json)
    except ClientError as e:
        if "No updates are to be performed" in e.response["Error"]["Message"]:
            print("La pile contient deja les instances et les alarmes (aucune modification).")
            verify()
            return
        raise
    print("Mise a jour de la pile en cours (quelques minutes)...")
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
    parser.add_argument("--key-name", default=KEY_NAME, help="paire de cles des instances")
    parser.add_argument("--ami", help="AMI a utiliser (sinon Amazon Linux 2023 la plus recente)")
    parser.add_argument("--profile", help="nom du profil d'instance contenant LabRole")
    parser.add_argument("--template-only", action="store_true")
    args = parser.parse_args()

    ami = args.ami or get_ami()
    profile = args.profile or get_instance_profile()
    if not args.template_only:
        ensure_key_pair(args.key_name)

    body = build_ec2_template(ami, args.key_name, profile).to_json()
    with open("vpc_ec2.json", "w") as f:
        f.write(body)
    print(f"Template ecrit dans vpc_ec2.json (AMI {ami}, profil {profile})")
    if not args.template_only:
        update_stack(body)
