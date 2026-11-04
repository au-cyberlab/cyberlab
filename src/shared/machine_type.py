import abc
import boto3

from src.shared.logger import Logger

class CPU:
    def __init__(self, data: dict):
        self.core = data["DefaultCores"]
        self.thread = data["DefaultThreadsPerCore"]
        self.vcpu = data["DefaultVCpus"]
        self.clock_speed = 0  # really low by default
        self.vendor = data["Manufacturer"]

        if data.get("SustainedClockSpeedInGhz"):
            self.clock_speed = data["SustainedClockSpeedInGhz"]

    def __str__(self):
        return f"""### CPU ({self.vendor})

Core Count: {self.core}

Thread Count Per Core: {self.thread}

VCPU Count: {self.vcpu}

Clock Speed: {self.clock_speed} GHz"""


class GPU:
    def __init__(self, data: dict):
        self.num = 0
        self.part_size = 0
        self.mem = 0
        self.type = ""
        self.vendor = ""

        if data:
            if data.get("LogicalGpuCount"):
                self.num = data["LogicalGpuCount"]
                self.part_size = data["GpuPartitionSize"]

            else:
                self.num = data["Count"]
                self.part_size = 1

            self.mem = data["MemoryInfo"]["SizeInMiB"]
            self.type = data["Name"]
            self.vendor = data["Manufacturer"]

    def __str__(self):
        if self.type != "":
            return f"""### GPU {self.type} ({self.vendor})

VRAM: {self.mem} MiB

Partition Size: {self.part_size}

Logical Count: {self.num}"""
        else:
            return ""


class MachineType(abc.ABC):
    @abc.abstractmethod
    def __init__(self, data: dict):
        raise NotImplementedError

    @abc.abstractmethod
    def is_better(self, target):
        raise NotImplementedError


class AWSMachineType(MachineType):
    def __init__(self, data: dict):
        self.type = data["InstanceType"]
        self.category = ""
        self.mem = data["MemoryInfo"]["SizeInMiB"]
        self.gpu = []
        self.costs = {}
        data["VCpuInfo"]["SustainedClockSpeedInGhz"] = data["ProcessorInfo"].get("SustainedClockSpeedInGhz")
        data["VCpuInfo"]["Manufacturer"] = data["ProcessorInfo"].get("Manufacturer")
        self.cpu = CPU(data["VCpuInfo"])

        if data.get("GpuInfo"):
            for gpu in data["GpuInfo"]["Gpus"]:
                self.gpu.append(GPU(gpu))

    def __str__(self):
        gpus = ""

        for i in self.gpu:
            if str(i) != "":
                gpus += str(i) + "\n"

        string = ""

        string += f"""---
## {self.type}
---
{str(self.cpu)}

### RAM
{self.mem} MiB
{gpus}
### Costs

"""
        for key in self.costs:
            string += f"{key} - {self.costs[key]} USD\n\n"

        return string

    # Returns True if machine has equal or better specs then target_specs
    def is_better(self, target_specs):
        gpu_num = 0
        if target_specs["gpu_count"] == 0 and len(self.gpu) > 0:
            return False

        for gpu in self.gpu:
            if target_specs["gpu_count"] != 0:
                gpu_num += gpu.num
                if target_specs["gpu_type"] != "" and target_specs["gpu_type"] != gpu.type:
                    return False
                if gpu.mem < target_specs["vram"]:
                    return False

        if gpu_num < target_specs["gpu_count"]:
            return False

        if self.cpu.vcpu < target_specs["cpu"]:
            return False
        if self.cpu.clock_speed < target_specs["clock_speed"]:
            return False
        if self.mem < target_specs["ram"]:
            return False

        return True


class MachineInfo(abc.ABC):
    @abc.abstractmethod
    def __init__(self):
        raise NotImplementedError

    @abc.abstractmethod
    def pull(self, *args):
        raise NotImplementedError

    @abc.abstractmethod
    def sort(self, *args):
        raise NotImplementedError


class AWSMachineInfo(MachineInfo):
    _instance = None
    machines = {}
    cache = {}
    zone = "ap-southeast-2a"
    pulled = False
    types = {
        "general":
        [
            "a1", "m1", "m2", "m3", "m4", "m5", "m5a", "m5ad", "m5d", "m5zn", "m6a", "m6g", "m6gd", "m6i", "m6id", "m6idn", "m6in", "m7a", "m7g", "m7gd", "m7i", "m7i-flex", "m8g", "m8gd", "m8i", "m8i-flex", "mac1", "mac2-m2", "mac2-m2pro", "mac-m4", "t1", "t2", "t3", "t3a", "t4g"
        ],
        "compute":
        [
            "c1", "c3", "c4", "c5", "c5a", "c5ad", "c5d", "c5n", "c6a", "c6g", "c6gd", "c6gn", "c6i", "c6id", "c6in", "c7g", "c7gd", "c7i", "c7i-flex", "c8g", "c8gd", "c8gn", "c8i", "c8i-flex"
        ],
        "memory":
        [
            "r3", "r4", "r5", "r5a", "r5ad", "r5b", "r5d", "r5dn", "r5n", "r6a", "r6g", "r6gd", "r6i", "r6id", "r6idn", "r6in", "r7g", "r7gd", "r7i", "r8g", "r8gd", "r8i", "r8i-flex", "u-3tb1", "u-6tb1", "u7i-6tb", "u7i-12tb", "u7in-16tb", "x1", "x1e", "x2idn", "x2iedn", "x8g", "z1d"
        ],
        "storage":
        [
            "d2", "d3", "d3en", "i2", "i3", "i3en", "i4g", "i4i", "i7i", "i7ie", "i8g", "i8ge", "im4gn", "is4gen"
        ],
        "accelerated":
        [
            "f2", "g4dn", "g5", "g6", "g6f", "gr6", "gr6f", "inf1", "inf2", "p4d", "p5", "p5e", "trn1"
        ],
        "hpc":
        [
            "hpc6a"
        ]
    }

    def __new__(cls, zone="ap-southeast-2a"):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls.zone = zone
        return cls._instance

    def __init__(self, zone="ap-southeast-2a"):
        self.zone = zone
        pass

    # Retrieves all machines in the availability zone provided
    def pull(self, costs=False):

        # Yields all instance types available in an availability zone
        def ec2_instance_types(availability_zones, region_name='ap-southeast-2'):
            ec2 = boto3.client('ec2', region_name=region_name)

            # return all instance type in the availability zone
            offers = ec2.describe_instance_type_offerings(
                LocationType='availability-zone',
                Filters=[
                    {
                        'Name': 'location',
                        'Values': availability_zones  # Replace with your target AZ
                    }
                ]
            )
            instance_types = []

            for offer in offers["InstanceTypeOfferings"]:
                instance_types.append(offer["InstanceType"])

            # return all instance type data
            describe_args = {}

            for i in range(0, len(instance_types), 100):
                while True:
                    describe_result = ec2.describe_instance_types(
                        InstanceTypes=instance_types[i:i+100],
                        Filters=[
                            {
                                "Name": "processor-info.supported-architecture",
                                "Values": [
                                    "x86_64"
                                ]
                            }
                        ],
                        **describe_args
                    )

                    yield from [i for i in describe_result['InstanceTypes']]
                    if 'NextToken' not in describe_result:
                        break

                    describe_args['NextToken'] = describe_result['NextToken']

        # Yields the spot price history for the input machines
        def get_costs(machines, zone, region_name="ap-southeast-2"):

            ec2 = boto3.client('ec2', region_name=region_name)

            describe_result = ec2.describe_spot_price_history(
                InstanceTypes=[instance_type for instance_type in machines],
                AvailabilityZone=zone,
            )
            yield from [i for i in describe_result['SpotPriceHistory']]

        if self.pulled:
            return

        for machine in ec2_instance_types(availability_zones=[self.zone]):
            full_instance_type = machine["InstanceType"].lower()
            instance_class = full_instance_type.split(".")[0]

            if instance_class not in self.machines:
                self.machines[instance_class] = {}

            if full_instance_type in self.machines[instance_class]:
                continue

            machine['zone'] = self.zone
            self.machines[instance_class][full_instance_type] = AWSMachineType(machine)

            for category in self.types:
                if instance_class in self.types[category]:
                    self.machines[instance_class][full_instance_type].category = category
                    break

        if costs:
            for instance_class in self.machines:
                Logger.debug(f"Pulling costs for: {instance_class}")
                for machine_cost in get_costs(machines=self.machines[instance_class], zone=self.zone):
                    self.machines[instance_class][machine_cost["InstanceType"].lower()].costs[machine_cost["ProductDescription"]] = machine_cost["SpotPrice"]

            Logger.debug("Collected the costs")

        self.pulled = True

    # Returns the category and class of a machine type
    # machine_info can be a category, class and type or just type
    # i.e. 'general', 't3' or 't3.medium'
    def input_type(self, machine_info="t3.medium"):
        machine_details = {
            "category": "",
            "class": "",
            "type": ""
        }

        # machine_info is a category
        if machine_info in self.types:
            machine_details["category"] = machine_info
            machine_details["type"] = "category"

        # machine_info is a class
        elif machine_info in self.machines:
            for category in self.types:
                if machine_info in self.types[category]:
                    machine_details["category"] = category
                    machine_details["class"] = machine_info
                    machine_details["type"] = "class"
                    break

        # machine_info is an instance
        else:
            machine_class = machine_info.split(".")[0]
            if machine_class in self.machines and machine_info in self.machines[machine_class]:
                machine_details["category"] = self.machines[machine_class][machine_info].category
                machine_details["class"] = machine_class
                machine_details["type"] = "instance"


        if machine_details["category"] == "":
            Logger.fatal(f"machine_info provided doesn't correspond to an instance: {machine_info}", title="No-Matching-Instance")

        return machine_details

    # Takes an instance type and returns the spec list
    def get_specs(self, instance_type="t3.medium"):
        instance_class = instance_type.split(".")[0]
        if instance_class not in self.machines or instance_type not in self.machines[instance_class]:
            return None

        machine = self.machines[instance_class][instance_type]

        return {
            "category": machine.category,
            "machine_class": instance_class,
            "cpu": machine.cpu.vcpu,
            "ram": machine.mem,
            "clock_speed": machine.cpu.clock_speed,
            "gpu_type": machine.gpu[0].type if len(machine.gpu) != 0 else "",
            "vram": machine.gpu[0].mem if len(machine.gpu) != 0 else 0,
            "gpu_count": machine.gpu[0].num if len(machine.gpu) != 0 else 0
        }

    # Sorts the input list of machines by memory, then cpu, then type
    def sort(self, machines):
        machines = sorted(machines, key=lambda d: (d.mem, d.cpu.vcpu, d.type.split(".")[0]))
        return machines

    # Returns a list of fallback machine types based on the input machine type
    def fallbacks(self, instance_type):
        if instance_type in self.cache:
            return self.cache[instance_type]

        machines = self.auto_select(self.get_specs(instance_type))
        if instance_type in machines:
            machines.remove(instance_type)

        self.cache[instance_type] = machines

        return machines

    # Takes in a specs dictionary and ensures the expected fields are there, adding in the defaults if necessary.
    def default_specs(self, specs=None):
        if specs is None:
            specs = {}

        if specs.get("cpu") is None:
            specs["cpu"] = 2

        if specs.get("ram") is None:
            specs["ram"] = 4096

        elif specs.get("ram") < 1024:
            specs["ram"] = specs["ram"] * 1024

        if specs.get("gpu_type") is None:
            specs["gpu_type"] = ""

        if specs.get("vram") is None:
            specs["vram"] = 0

        elif specs.get("vram") < 1024:
            specs["vram"] = specs["vram"] * 1024

        if specs.get("gpu_count") is None:
            specs["gpu_count"] = 0

        if specs.get("clock_speed") is None:
            specs["clock_speed"] = 0

        if specs.get("machine_class") is None:
            specs["machine_class"] = "t3"

        if specs.get("category") is None:
            specs["category"] = "general"

        return specs

    # Based on the input specs returns up to the input 'num' number of machine types with the most similar specs
    def auto_select(self, specs, num=10):

        # Takes in a list of machines and returns the machines that have equal or better specs then 'input_specs'
        def cull_candidates(_candidates):
            successful_candidates = []

            for candidate in _candidates:
                if candidate.is_better(input_specs):
                    successful_candidates.append(candidate)

            return successful_candidates

        # takes in a key word and returns a list of candidates based on the keyword
        def get_candidate_list_by_keyword(keyword):
            if keyword == "class":
                if input_specs["machine_class"] == "":
                    return []

                return [self.machines[input_specs["machine_class"]][machine_type] for machine_type in self.machines[input_specs["machine_class"]]]

            elif keyword == "category":
                if input_specs["category"] == "" or input_specs["category"] not in self.types:
                    return []

                instances = [self.machines[machine_class] for machine_class in self.types[input_specs["category"]] if machine_class != input_specs["machine_class"] and machine_class in self.machines]
                return [a for b in instances for a in b.values()]

            elif keyword == "all":
                instances = [self.machines[machine_class] for machine_class in self.machines if machine_class != input_specs["machine_class"] and machine_class in self.machines and machine_class not in self.types[input_specs["category"]]]
                return [a for b in instances for a in b.values()]

            elif keyword == "no_gpu":
                if input_specs["gpu_type"] == "":
                    return []

                input_specs["gpu_type"] = ""
                instances = [self.machines[machine_class] for machine_class in self.machines if machine_class != input_specs["machine_class"] and machine_class in self.machines and machine_class not in self.types[input_specs["category"]]]
                return [a for b in instances for a in b.values()]

            return []

        input_specs = self.default_specs(specs)
        ordered_candidates = []

        for check_scope in ("class", "category", "all", "no_gpu"):
            candidates = get_candidate_list_by_keyword(check_scope)

            for candidate in self.sort(cull_candidates(candidates)):
                if candidate.type not in ordered_candidates:
                    ordered_candidates.append(candidate.type)

            if len(ordered_candidates) >= num:
                break

        if num > 1:
            self.cache[ordered_candidates[0]] = ordered_candidates[1:num]

        return ordered_candidates[:num]


if __name__ == "__main__":
    test = AWSMachineInfo("ap-southeast-2b")
