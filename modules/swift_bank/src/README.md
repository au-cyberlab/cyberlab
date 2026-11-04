# 🏦 SWIFT Bank Heist Simulator

This Docker image simulates a terminal-based SWIFT banking environment inspired by real-world events such as the Bangladesh Bank heist. 

## 📦 Image

- Docker Hub: [`wasabi1092/swift_bank`](https://hub.docker.com/r/wasabi1092/swift_bank)
- Size: ~396.1MB
- Base: Python + Flask (or update based on your base image)

---

## 🚀 Quick Start

### 0. Pull the image

Image should already be up, if not, contact wasabi#1092 on discord.
If you've made changes, also let wasabi#1092 know (this is until a proper package can be made for this)
```bash
docker pull wasabi1092/swift_bank
```

### 1. Setup the inventory for the playbook

The following hosts must be defined:

`bank-master` - The master node for the bank.
`bank-workers` - All worker nodes for the bank.

The following variables must be defined:

`k9s_link` - The k9s link for the version of k9s to be installed. At the time of writing, this was:
`https://github.com/derailed/k9s/releases/download/v0.50.9/k9s_linux_amd64.deb`

If using the existing inventory, then only `bank-master` and `bank-workers` need to be changed in `ansible/inventory/bank.yml`.
`k9s_link` has already been defined. If using a different version of k9s, change it in `ansible/inventory/group_vars/all.yml`

You will not need to setup up clusters - you can do this with a fresh set of machines.

### 2. Run the playbook

Assuming you are in the root directory, run the following:

```bash
cd ansible/playbooks

ansible-playbook deploy_bank.yml -i <path-to-inventory>
```

If using the current inventory layout, then do:
```bash
cd ansible/playbooks

ansible-playbook deploy_bank.yml -i ../inventory
```

Wait for the playbook to finish running. If there are any issues or if you are unsure whether it ran properly, the expected output should look something like:
```
PLAY RECAP ************************************************************************************************************************************************************************
bank-master                : ok=26   changed=18   unreachable=0    failed=0    skipped=0    rescued=0    ignored=2   
bank-worker1               : ok=2    changed=1    unreachable=0    failed=0    skipped=0    rescued=0    ignored=0   
bank-worker2               : ok=2    changed=1    unreachable=0    failed=0    skipped=0    rescued=0    ignored=0   
bank-worker3               : ok=2    changed=1    unreachable=0    failed=0    skipped=0    rescued=0    ignored=0
```

You can ignore the `ignored` field in the `bank-master` line. These are checks that the playbook runs just to be sure that things are setup as expected.
The important thing is that nothing failed, skipped, or was unreachabe.

After this, the service will be available on the cluster at `swift_bank.bank-applications.svc.cluster.local:5001`

You can use k9s to access the shell and run the scripts from there, or an interface can be created to interact with the bank.

### Managing the bank

**You can update the bank manifests by doing the following:**
```bash
cd ansible/playbooks

ansible-playbook update_bank.yml -i ../inventory
```

**You can remove the bank by doing the following:**
```bash
cd ansible/playbooks

ansible-playbook destroy_bank.yml -i ../inventory
```

