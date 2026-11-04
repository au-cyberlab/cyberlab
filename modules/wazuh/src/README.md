# Wazuh

Wazuh is a Security Operations Center (SOC) that monitors machines for events and posts them to an API.

## How to Use

Add the playbooks `deploy_wazuh.yml` and `deploy_wazuh_agents.yml` to the `plays_to_run.yml`
Include `wazuh.yml` in `deployment_config.yml`.

SOC should automatically deploy as part of your environment and deploy an agent to every machine, which is fairly lightweight.

Inside `wazuh.yml`, it is possible to specify the CPU and memory allocation for workers and master nodes.

```yml
environment_vars:
  branch: env/wazuh # doesn't exist yet
  install_k9s: true
  install_flux: false
  auto_deploy: true
  spec:
    worker:
      replicas: 4
      cpu: 1
      memory: 1Gi
    master:
      replicas: 1
      cpu: 3
      memory: 12Gi
```

Typically, the master node needs high core count and high memory allocation, otherwise the SOC will crash (it will automatically restart, but will crash during monitoring).

The worker nodes can be lighter, but the minimum recommended specs sit at about 1 core and 1 GB of ram, however you need a higher worker count or higher ram allocation if your environment is larger.

The minimum recommended specifications for wazuh are what has been deployed in the cluster.
While there is space for more it is recommended that you instead increase the memory allocated to each worker since we are limited by core count. If you need more workers for more machines then you will need to add additional worker nodes.

The recommended worker node is as such:

```yaml
instances:
  Worker_1:
    size: 60
    instance_type: r5.xlarge
    ami: ami-0111f46977d33b84b
    OS: Ubuntu
    instance_role: Worker
```

You can allocate up to 4-6 GB safely per worker node without kubernetes complaining.

In order to port forward wazuh, you need the IP of the master node.

Dig the master node of your wazuh cluster and note the ip.

Exit out of aws and ssh back in with:

```bash
ssh -i cyberlab-jumpbox-key.pem -L 3000:<WAZUH_IP>:30000 USER@HOST
```

Now you can access the wazuh dashboard at `https://localhost:3000`

The credentials are as follows:
Username: `admin`
Password: `SecretPassword`

If you intend to interact with Wazuh using the API, the port is exposed on the master node at port `31000`

## Custom Rules and Decoders

### Rules
Wazuh by default has a bunch of rules built in.

You can find a list of [rules](https://github.com/wazuh/wazuh/tree/master/ruleset/rules) on the wazuh repository.

In order to override one of these, rules, we must first find a rule to bind it to.

For instance, if I wanted to overwrite the successful ssh authentication rule, to give it a better description, I would copy the original rule from the repository, which has an id of `5715`.

```xml
<group name="syslog,sshd,">
  ...
  <rule id="5715" level="3">
    <if_sid>5700</if_sid>
    <match>^Accepted|authenticated.$</match>
    <description>sshd: authentication success.</description>
    <mitre>
      <id>T1078</id>
      <id>T1021</id>
    </mitre>
    <group>authentication_success,gdpr_IV_32.2,gpg13_7.1,gpg13_7.2,hipaa_164.312.b,nist_800_53_AU.14,nist_800_53_AC.7,pci_dss_10.2.5,tsc_CC6.8,tsc_CC7.2,tsc_CC7.3,</group>
  </rule>
</group>
```

Make sure you note down the group that it is in as well.
Then, after you have copied it, you can modify what ever you want (with the exception of `if_sid`, and some other statements used for management). Once your changes have been applied, ensure that you put `overwrite="yes"` into the rule field i.e. `<rule id="5715" level="3" overwrite="yes">` to let wazuh know to overwrite the rule.

Take this modified string and put it into `containers/wazuh/patches/config/indexer-rules.yml`.

If a file for the category of overrides is not present, make one - otherwise just append it to the end of an existing file in the configmap.
If you are unsure of how configmaps work, ask someone or look it up - there is plenty of documentation around and it should be fairly straightforward.

It is recommended that you run Wazuh at least once before you attempt to change rules, because it is much faster and easier to look up rules in Wazuh.

If you are writing a custom rule, ensure that you bind it to a decoder (or bind your set of rules to a decoder).
Typically, use ID numbers between 100000 and 120000 to avoid clashes with existing wazuh rules.

Wazuh has some more detailed [documentation](https://documentation.wazuh.com/current/user-manual/ruleset/rules/custom.html) on how to write rules.

### Decoders

Like rules, wazuh has a lot of decoders that are preset. They allow wazuh to take logs and decode them into useful information that rules can use.

This uses regex, and logs are read line by line. The method for modifying decoders is exactly the same, as rules, but there is no need to note the group for it (there won't be one).

You can find a list of existing decoders [here](https://github.com/wazuh/wazuh/tree/master/ruleset/decoders).

Wazuh has some more detailed [documentation](https://documentation.wazuh.com/current/user-manual/ruleset/decoders/index.html) on how to write decoders.
