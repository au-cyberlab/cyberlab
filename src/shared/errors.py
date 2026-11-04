from src.shared.logger import Logger

class PulumiError(Exception):
	def __init__(self, message, item, _object):
		self.message = message
		self.item = item  # specific aws name
		self.object = _object  # type of pulumi object (instance, subnet, etc.)
		self.error_type = "error"

	def __str__(self):
		return self.message

	def display(self):
		Logger.error(str(self))

class PulumiWarning:
	def __init__(self, message, item, _object):
		self.message = message
		self.item = item
		self.object = _object
		self.error_type = "warning"

	def __str__(self):
		return self.message

	def display(self):
		Logger.warn(str(self))


def ParsePulumiErrors(e, WorkflowBranch):
	def ParseError(error):
		if "(" not in error:
			return None

		lines = error.split("\n")
		item = notice = error_type = pulumi_object = ""

		for lineIndex in range(len(lines)):
			line = lines[lineIndex]

			if lineIndex == 0:
				line = line.replace(" ", "")
				pulumi_object = line.split("(")[0]
				item = line.split("(")[1].replace("):", "")

				if pulumi_object == "aws:ec2:Instance":
					item = item.replace(f"{WorkflowBranch}_", "")
					item = item.replace(f"CyberLab-", "")
					item = item.replace(f"_Instance", "")

			else:
				if "warning:" in line:
					error_type = "warning"
					notice = line.split("warning:")[-1]

				elif "error:" in line:
					error_type = "error"
					notice = line.split("error:")[-1]

				else:
					notice += line.strip() + "\n"


		if error_type == "warning":
			return PulumiWarning(notice, item, pulumi_object)

		else:
			return PulumiError(notice, item, pulumi_object)

	errors = e.args[0].split("stdout:")[1].split("Diagnostics:\n")[1].split("\n\n")

	return [ParseError(error) for error in errors]
