import sys

import boto3
from troposphere import GetAtt, GetAZs, Join, Output, Parameter, Ref, Select, Sub, Tags, Template
from troposphere import ec2

REGION = "us-east-1"
STACK_NAME = "polystudent-vpc-aurelien-stack"
ENV_NAME = "polystudent-vpc-aurelien"
SG_NAME = "polystudent-sg-aurelien"


def build_template():
    t = Template()
    t.set_description(
        "This deploys a VPC, with a pair of public and private subnets spread "
        "across two Availability Zones. It deploys an internet gateway, with a "
        "default route on the public subnets. It deploys a pair of NAT gateways "
        "(one in each AZ), and default routes for them in the private subnets."
    )

    # --- Parametres (Fig. 1 et 2) ---
    env = t.add_parameter(Parameter(
        "EnvironmentName", Type="String", Default=ENV_NAME,
        Description="environment is prefixed to resource names"))
    vpc_cidr = t.add_parameter(Parameter(
        "VpcCIDR", Type="String", Default="10.0.0.0/16",
        Description="VPC " + ENV_NAME))
    pub1_cidr = t.add_parameter(Parameter(
        "PublicSubnet1CIDR", Type="String", Default="10.0.0.0/24",
        Description="public subnet in Availability Zone 1"))
    pub2_cidr = t.add_parameter(Parameter(
        "PublicSubnet2CIDR", Type="String", Default="10.0.16.0/24",
        Description="public subnet in Availability Zone 2"))
    priv1_cidr = t.add_parameter(Parameter(
        "PrivateSubnet1CIDR", Type="String", Default="10.0.128.0/24",
        Description="private subnet in Availability Zone 1"))
    priv2_cidr = t.add_parameter(Parameter(
        "PrivateSubnet2CIDR", Type="String", Default="10.0.144.0/24",
        Description="private subnet in Availability Zone 2"))

    # --- VPC (Fig. 1) ---
    vpc = t.add_resource(ec2.VPC(
        "VPC", CidrBlock=Ref(vpc_cidr), EnableDnsSupport=True, EnableDnsHostnames=True,
        Tags=Tags(Name=Ref(env))))

    # --- Sous-reseaux (Fig. 3) ---
    def subnet(name, az_index, cidr, public, label):
        return t.add_resource(ec2.Subnet(
            name, VpcId=Ref(vpc),
            AvailabilityZone=Select(az_index, GetAZs("")),
            CidrBlock=Ref(cidr), MapPublicIpOnLaunch=public,
            Tags=Tags(Name=Sub("${EnvironmentName} " + label))))

    pub1 = subnet("PublicSubnet1", 0, pub1_cidr, True, "Public Subnet (AZ1)")
    pub2 = subnet("PublicSubnet2", 1, pub2_cidr, True, "Public Subnet (AZ2)")
    priv1 = subnet("PrivateSubnet1", 0, priv1_cidr, False, "Private Subnet (AZ1)")
    priv2 = subnet("PrivateSubnet2", 1, priv2_cidr, False, "Private Subnet (AZ2)")

    # --- Internet Gateway (Fig. 5) ---
    igw = t.add_resource(ec2.InternetGateway("InternetGateway", Tags=Tags(Name=Ref(env))))
    t.add_resource(ec2.VPCGatewayAttachment(
        "InternetGatewayAttachment", InternetGatewayId=Ref(igw), VpcId=Ref(vpc)))

    # --- EIP et NAT Gateways (Fig. 6) ---
    eip1 = t.add_resource(ec2.EIP("NatGateway1EIP", DependsOn="InternetGatewayAttachment", Domain="vpc"))
    eip2 = t.add_resource(ec2.EIP("NatGateway2EIP", DependsOn="InternetGatewayAttachment", Domain="vpc"))
    nat1 = t.add_resource(ec2.NatGateway(
        "NatGateway1", AllocationId=GetAtt(eip1, "AllocationId"), SubnetId=Ref(pub1)))
    nat2 = t.add_resource(ec2.NatGateway(
        "NatGateway2", AllocationId=GetAtt(eip2, "AllocationId"), SubnetId=Ref(pub2)))

    # --- Table de routage publique (Fig. 3 et 7) ---
    pub_rt = t.add_resource(ec2.RouteTable(
        "PublicRouteTable", VpcId=Ref(vpc),
        Tags=Tags(Name=Sub("${EnvironmentName} Public Routes"))))
    t.add_resource(ec2.Route(
        "DefaultPublicRoute", DependsOn="InternetGatewayAttachment",
        RouteTableId=Ref(pub_rt), DestinationCidrBlock="0.0.0.0/0", GatewayId=Ref(igw)))
    t.add_resource(ec2.SubnetRouteTableAssociation(
        "PublicSubnet1RouteTableAssociation", RouteTableId=Ref(pub_rt), SubnetId=Ref(pub1)))
    t.add_resource(ec2.SubnetRouteTableAssociation(
        "PublicSubnet2RouteTableAssociation", RouteTableId=Ref(pub_rt), SubnetId=Ref(pub2)))

    # --- Tables de routage privees (Fig. 8) ---
    for i, (nat, priv) in enumerate([(nat1, priv1), (nat2, priv2)], start=1):
        rt = t.add_resource(ec2.RouteTable(
            f"PrivateRouteTable{i}", VpcId=Ref(vpc),
            Tags=Tags(Name=Sub("${EnvironmentName} Private Routes (AZ%d)" % i))))
        t.add_resource(ec2.Route(
            f"DefaultPrivateRoute{i}", RouteTableId=Ref(rt),
            DestinationCidrBlock="0.0.0.0/0", NatGatewayId=Ref(nat)))
        t.add_resource(ec2.SubnetRouteTableAssociation(
            f"PrivateSubnet{i}RouteTableAssociation", RouteTableId=Ref(rt), SubnetId=Ref(priv)))

    # --- Security group (Fig. 9) ---
    def rule(proto, frm, to):
        return ec2.SecurityGroupRule(IpProtocol=proto, FromPort=frm, ToPort=to, CidrIp="0.0.0.0/0")

    t.add_resource(ec2.SecurityGroup(
        "IngressSecurityGroup",
        GroupName=SG_NAME,
        GroupDescription="Security group allows SSH, HTTP, HTTPS, MSSQL, etc...",
        VpcId=Ref(vpc),
        SecurityGroupIngress=[
            rule("tcp", 22, 22),      # SSH
            rule("tcp", 80, 80),      # HTTP
            rule("tcp", 443, 443),    # HTTPS
            rule("tcp", 53, 53),      # DNS (tcp)
            rule("udp", 53, 53),      # DNS (udp)
            rule("tcp", 1433, 1433),  # MSSQL
            rule("tcp", 5432, 5432),  # PostgreSQL
            rule("tcp", 3306, 3306),  # MySQL
            rule("tcp", 3389, 3389),  # RDP
            rule("tcp", 1514, 1514),  # OSSEC
            rule("tcp", 9200, 9300),  # ElasticSearch
        ]))

    # --- Sorties (Fig. 1 et 4) ---
    t.add_output([
        Output("VPC", Description="A reference to the created VPC", Value=Ref(vpc)),
        Output("PublicSubnets", Description="A list of the public subnets",
               Value=Join(",", [Ref(pub1), Ref(pub2)])),
        Output("PrivateSubnets", Description="A list of the private subnets",
               Value=Join(",", [Ref(priv1), Ref(priv2)])),
        Output("PublicSubnet1", Description="A reference to the public subnet in Availability Zone 1",
               Value=Ref(pub1)),
        Output("PublicSubnet2", Description="A reference to the public subnet in Availability Zone 2",
               Value=Ref(pub2)),
        Output("PrivateSubnet1", Description="A reference to the private subnet in Availability Zone 1",
               Value=Ref(priv1)),
        Output("PrivateSubnet2", Description="A reference to the private subnet in Availability Zone 2",
               Value=Ref(priv2)),
    ])
    return t


def deploy(template_json):
    account = boto3.client("sts", region_name=REGION).get_caller_identity()["Account"]
    role_arn = f"arn:aws:iam::{account}:role/LabRole"

    cfn = boto3.client("cloudformation", region_name=REGION)
    cfn.create_stack(StackName=STACK_NAME, TemplateBody=template_json)
    print("Creation de la pile en cours (quelques minutes, NAT Gateways)...")
    cfn.get_waiter("stack_create_complete").wait(StackName=STACK_NAME)

    print("\nPile creee. Ressources :")
    for r in cfn.describe_stack_resources(StackName=STACK_NAME)["StackResources"]:
        print(f"  {r['LogicalResourceId']:40} {r['ResourceType']:40} {r['ResourceStatus']}")


def delete():
    cfn = boto3.client("cloudformation", region_name=REGION)
    cfn.delete_stack(StackName=STACK_NAME)
    print("Suppression de la pile en cours...")
    cfn.get_waiter("stack_delete_complete").wait(StackName=STACK_NAME)
    print("Pile supprimee.")


if __name__ == "__main__":
    if "--delete" in sys.argv:
        delete()
    else:
        body = build_template().to_json()
        with open("vpc.json", "w") as f:
            f.write(body)
        print("Template ecrit dans vpc.json")
        if "--template-only" not in sys.argv:
            deploy(body)
