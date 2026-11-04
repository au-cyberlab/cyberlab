import pulumi_aws as aws
import pulumi.automation as auto
import boto3
import os
import sys

from src.shared.utility import get_main_stack_identity
from src.shared.logger import Logger

MAIN_STACK_NAME, MAIN_PROJECT_NAME, VPC_NAME = get_main_stack_identity()


def doNothing():
	pass

def CheckAndDestroyMainStack():
	network_stack_name, network_project_name, vpc_name = get_main_stack_identity(networking_stack=True)
	Logger.info(f"Checking networking stack '{network_stack_name}'")

	try:
		NetworkingStack = auto.select_stack(
			stack_name=network_stack_name,
			project_name=network_project_name,
			program=doNothing
		)
	except auto.StackNotFoundError:
		NetworkingStack = None

	if NetworkingStack is not None and "stack_up" not in NetworkingStack.outputs():
		NetworkingStack.destroy()

	Logger.info(f"Checking main stack '{MAIN_STACK_NAME}'")
	MainStack = auto.select_stack(
		stack_name=MAIN_STACK_NAME,
		project_name=MAIN_PROJECT_NAME,
		program=doNothing
	)

	MainStackOutputs = MainStack.outputs()
	if "vpc_id" not in MainStackOutputs:
		Logger.warn("No vpc_id found in main stack. Deleting main stack.")
		MainStack.destroy()

	else:
		vpc_id = MainStackOutputs["vpc_id"].value

		Logger.info("Checking if other environments are up")
		# Use boto3 to get subnets for the VPC
		ec2 = boto3.client("ec2")

		response = ec2.describe_subnets(
			Filters=[
				{"Name": "vpc-id", "Values": [vpc_id]}
			]
		)

		subnets = [a['CidrBlock'] for a in response["Subnets"]]

		if len(subnets) <= 2:
			Logger.info("No other environments present. Destroying the administration infrastructure")
			try:
				Logger.info(f"Destroying {network_stack_name}")
				if NetworkingStack is not None:
					NetworkingStack.destroy()

			except auto.errors.ConcurrentUpdateError:
				Logger.error("networking stack has a lock. Trying to destroy.")
				NetworkingStack.cancel()
				NetworkingStack.destroy()
				Logger.error("networking stack destroyed.")

			try:
				Logger.info(f"Destroying {MAIN_STACK_NAME}")
				MainStack.destroy()

			except auto.errors.ConcurrentUpdateError:
				Logger.fatal("Main stack has lock. Exiting.", title="Main-Stack-Locked")

			Logger.info(f"All AWS systems associated with stack {MAIN_STACK_NAME} have been stopped")

		else:
			Logger.info("Other environments are running")


DeploymentUser = os.environ.get("ACTION_RUNNER")
WorkflowBranch = os.environ.get("WORKFLOW_BRANCH").replace("/", "-")

try:
	Stack = auto.select_stack(
		stack_name=f"CyberLab-{WorkflowBranch}-Stack",
		project_name=f"CyberLab-{WorkflowBranch}-Project",
		program=doNothing
	)

except auto.StackNotFoundError:
	Logger.error("There is no environment associated with your branch")
	CheckAndDestroyMainStack()
	sys.exit(0)

Logger.info("Destroying environment")
try:
	Stack.destroy()

except auto.errors.ConcurrentUpdateError as e:
	Logger.error("There is a lock on your stack, canceling it before destroying environment")
	Stack.cancel()
	Stack.destroy()

except auto.errors.CommandError as e:
	Logger.fatal(msg="Please do not try and deploy or destroy your branch, and contact a tutor immediately.", title="BIG ERROR")

Logger.info("Your environment has been destroyed :)")
CheckAndDestroyMainStack()
