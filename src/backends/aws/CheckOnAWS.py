import pulumi
import boto3
import pulumi.automation as auto
from pulumi import StackReference
import os
import sys

def doNothing():
	pass


# Builds a per-branch summary of running instances inside a single VPC.
def SummariseVPC(vpc_data):
	deployed_branches = {}

	for reservation in vpc_data["Reservations"]:
		for instance in reservation['Instances']:
			branch = ""
			deployer = ""
			for tag in instance["Tags"]:
				if tag["Key"] == "deployed_branch":
					branch = tag["Value"]
					if tag["Value"] not in deployed_branches:
						deployed_branches[branch] = {"instance_counter": 0}

					deployed_branches[branch]["instance_counter"] += 1

				elif tag["Key"] == "deployment_user":
					deployer = tag["Value"]

			if branch not in deployed_branches:
				return "Current AWS system does not have an associated branch, check logs to debug"

			deployed_branches[branch]["deployer"] = deployer

	summary = ""
	for branch in deployed_branches:
		if branch == "Main":
			continue

		summary += f'''- Branch: `{branch}` has {deployed_branches[branch]["instance_counter"]} instances deployed by: `{deployed_branches[branch]["deployer"]}`
'''
	return summary


def FormatSummary(main_stack_name, summary):
	return f"**{main_stack_name}**\n{summary}".rstrip() + "\n"


def DiscordMsgFromTaggedVPCs(ec2):
	# Discover every main-stack VPC by tag rather than reading deployment_config.yml,
	# so the report stays accurate even if the YAML has drifted from what's actually deployed.
	# Returns (msg, set_of_main_stack_names_seen). The seen-set lets the legacy fallback
	# skip any main stack already covered here, avoiding duplicate sections.
	vpcs = ec2.describe_vpcs(Filters=[{"Name": "tag:cyberlab:role", "Values": ["main"]}])["Vpcs"]
	sections = []
	seen = set()
	for vpc in vpcs:
		tags = {t["Key"]: t["Value"] for t in vpc.get("Tags", [])}
		main_stack_name = tags.get("cyberlab:main-stack", "<unknown>")
		seen.add(main_stack_name)

		instances = ec2.describe_instances(Filters=[{"Name": "vpc-id", "Values": [vpc["VpcId"]]}])
		sections.append(FormatSummary(main_stack_name, SummariseVPC(instances)))

	return "".join(sections), seen


# --- BEGIN LEGACY FALLBACK ---
# Covers the transition window where the shared CyberLab-Main-Stack VPC pre-dates the
# cyberlab:role tag. Once the next major release is cut and the shared main has been
# re-deployed (and is therefore tagged), delete this function and the call site below
# marked with the matching END marker. After removal, every main stack is discoverable
# by tag and no Pulumi-state lookup is needed.
def DiscordMsgLegacyFallback(ec2, already_seen):
	if "CyberLab-Main-Stack" in already_seen:
		return ""
	try:
		MainStack = auto.select_stack(
			stack_name="CyberLab-Main-Stack",
			project_name="CyberLab-Main-Project",
			program=doNothing
		)
	except auto.StackNotFoundError:
		return ""

	MainStackOutputs = MainStack.outputs()
	if "vpc_id" not in MainStackOutputs:
		return ""

	vpc_id = MainStackOutputs["vpc_id"].value
	instances = ec2.describe_instances(Filters=[{"Name": "vpc-id", "Values": [vpc_id]}])
	return FormatSummary("CyberLab-Main-Stack", SummariseVPC(instances))
# --- END LEGACY FALLBACK ---


ec2 = boto3.client("ec2")

tagged_msg, seen = DiscordMsgFromTaggedVPCs(ec2)

# --- BEGIN LEGACY FALLBACK CALL ---
legacy_msg = DiscordMsgLegacyFallback(ec2, seen)
# --- END LEGACY FALLBACK CALL ---

msg = tagged_msg + legacy_msg

if not msg:
	sys.exit("Main stack not up, no environments running")

print("Main stack(s) discovered, building status message")

with open(os.environ["GITHUB_OUTPUT"], "a") as file:
	file.write("disc_msg<<EOF\n")
	file.write(msg)
	file.write("EOF\n")
