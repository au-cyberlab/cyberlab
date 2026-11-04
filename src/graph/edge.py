from src.graph.machine import Machine
class Edge:
	
	def __init__(self,
				 tailNode: Machine,
				 headNode: Machine
				 ):
		self.headNode = headNode
		self.tailNode = tailNode
		
		self.name = self.getName()
		self.connectionType = self.GetConnectionType()
		self.subnet = None
		
	def getName(self):
		return f"{self.headNode.GetConnectionName()} -> {self.tailNode.GetConnectionName()}"
	
	def GetConnectionType(self):
		# For a kubernetes cluster connection
		if self.headNode.role in ["Master", "Worker"] and self.tailNode.role in ["Master", "Worker"]:
			return "Cluster"
		
		elif self.headNode.role == "Gateway" or self.tailNode.role == "Gateway":
			return "Gateway"
		
		# For a networking connection
		else:
			return "Networking"