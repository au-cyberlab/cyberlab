import yaml
from copy import deepcopy
from markdown_pdf import MarkdownPdf, Section
from src.shared.machine_type import AWSMachineInfo
# a list of all aws types and their categories

zones = ["2a", "2b", "2c"]
info = []
for zone in zones:
    machines = {
        "general": [],
        "compute": [],
        "memory": [],
        "storage": [],
        "accelerated": [],
        "hpc": []
    }
    info.append(AWSMachineInfo(f"ap-southeast-{zone}"))
    info[-1].pull()
    for category in machines:
        for item in info[-1].machines:
            if item in info[-1].types[category]:
                for machine in info[-1].machines[item]:
                    machines[category].append(info[-1].machines[item][machine])

    with open(f"./cluster/artifacts/instances{zone}.md", "w+") as file:
        for key in machines:
            file.write(f"---\n# {key.upper()}\n")
            for item in machines[key]:
                file.write(str(item))

    with open(f"./cluster/artifacts/instances{zone}.md", "r") as file:
        md = file.read()
    pdf = MarkdownPdf()
    pdf.add_section(Section(md))
    pdf.save(f"./cluster/artifacts/instances{zone}.pdf")
    temp = {}
    machine = {}
    for key in machines:
        temp[key] = []
        for item in machines[key]:
            machine = deepcopy(item.__dict__)
            if type(item.cpu) != type({}):
                machine['cpu'] = item.cpu.__dict__

            if len(item.gpu) > 0:
                for gpu in range(len(item.gpu)):
                    machine['gpu'][gpu] = item.gpu[gpu].__dict__
            temp[key].append(deepcopy(machine))

    with open(f"./cluster/artifacts/instances{zone}.yml", "w+") as file:
        yaml.safe_dump(temp, file)


"""
Instance Data format:

- type: name
  gpu:
    count: 8 # amount of "gpus"
    part_size: .125 # fraction of gpu allocated per virtual gpu
    mem: 81920 # MiB
    type: H100
  mem: 4096 # MiB
  cpu:
    core: 2
    thread: 1 # per core
    vcpu: 2
    clock_speed: 2.3 # GHz
  cost: # $ p hr (is it USD by default when querying)?
    rhel:
    ubuntu:
    win:
    suse:
    linux:
"""
