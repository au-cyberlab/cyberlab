# DNS

Setting up basic DNS in the CyberLab

## AWS

It's fairly simple to setup DNS in AWS, however you need to follow these steps very carefully or it could cost you at least 10-20 minutes of time in redeploying

Inside `configs/deployment_config.yml`, include `dns.yml` as one of the files for deployment.

You have a togglable option inside `configs/infrastructure/dns.yml` which is:

`install_mail`: This specifies whether you want a mail server and MX records to be written for each namespace
This requires you to pass the flag `mail_node`, otherwise the ansible playbook will not properly run.

`mail_node` requires you to specify the hostname that ansible uses. For instance, inside the environment `example`, if you had the instance `Worker_1`, then the hostname would be `example_Worker_1`

Inside `ansible/playbooks/plays_to_run.yml`, to ensure that it runs correctly, `dns/aws_setup.yml` should be the FIRST playbook that is run. This will not affect your future setups, but allows the DNS to be properly setup, which doesn't take long.

## Ronin

Ronin is easier to work with, but still fairly annoying.

Inside `ansible/inventory/ronin_dns.yml`, you'll find the following (or similar)

```yaml
clusters:
  hosts:
    master_1:
      ansible_host: xavier-master.uoa.cloud
    master_2:
      ansible_host: xavier-master2.uoa.cloud
    test:
      ansible_host: xavier-test.uoa.cloud

all:
  hosts:
    dns_server:
      ansible_host: xavier-dns.uoa.cloud
      install_mail: true
      mail_node: test
  children:
    clusters:
```

`clusters` defines the hosts that you want to assign DNS to, which can include your mailserver as well.
`dns_server` is for your DNS machine.

`install_mail` is whether you want MX records for each machine, and `mail_node` points to the ansible machine which has the mail server installed.

After that, from the root folder of the Cyberlab repository, simply run:

```bash
ansible-playbook ansible/playbooks/dns/ronin_setup.yml -i ansible/inventory/ronin_dns.yml
```

This playbook is designed to be run separately from your other playbooks that you might have. I advise that you run your other setups before running this playbook, as you will end up removing a large portion of network access and will reroute it through the new dns server instead.
