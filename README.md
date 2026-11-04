> [!WARNING]
> The CyberLab is still under development. Some systems may not work as intended. 
> We are not currently accepting issues or PRs.
> Documentation is still being written. 

# CyberLab
A system for concurrently managing multiple adjacent cyber ranges. 

## About

CyberLab is a cyber range developed at [Adelaide University](https://adelaideuni.edu.au/). It aims to replicate real-world networks and interconnected critical infrastructure systems to enable cybersecurity research. The simulated environment allows researchers to test and develop new defensive techniques and tools to counter emerging cyber threats. Most importantly, it models cascading failures across systems — an attack on a power plant, for instance, could shut down hospitals, traffic systems. Social media could become rife with disinformation. This interconnectedness allows researchers to respond to realistic scenarios rather than isolated incidents.

Cyber ranges are deployed and destroyed dynamically in the CyberLab, each isolated from one another. Different researchers may deploy different systems, e.g. one might deploy a hospital and a traffic system, while another might deploy every available system for a large scale trial. Cyber ranges are deployed with Ansible to virtual machines in AWS (these are managed with Pulumi). We aim to expand deployment to physical hardware and other cloud providers in the future. Federated cyber ranges are an area of active discussion.

## Documentation
We are getting there on this. For now here is how you can use the CyberLab:

To do the following you will need an aws account, an s3 bucket and to create a pulumi stack in that s3 bucket. 

Steps to use:
1. Clone the repo and then push it to a new private repository. It uses GitHub actions to deploy and destroy the range. 
2. Add in the following GitHub action secrets:
    ```
    ROLE_TO_ASSUME - The AWS role to assume (How you log into AWS). 
    PULUMI_URL - The URL to your s3 bucket with the Pulumi configs.
    PULUMI_CONFIG_PASSPHRASE - Your Pulumi config passphrase.
    FLUX_TOKEN - GitHub token used to access the repo with this code in it.  
    CYBERLAB_JUMPBOX_PRIVATE_KEY - An SSH Private key used to access the CyberLab.
    CYBERLAB_MAIN_JUMPBOX_ADMIN_PRIVATE_KEY - Another SSH Private key used to access the CyberLab.
    AGE_SECRET_KEY - SOPS AGE key used to encrypt kubernetes things.
    CYBERLAB_WIRGUARD_KEY_SEED - Seed for the wireguard keys so they are deterministic.
    DISCORD_WEBHOOK - Discord webhook that will check for running deployments each day. To disable this remove .github/workflows/CheckOnAWS.yml
    ```
3. Configure your deployment in `configs/deployment_config.yml`
4. Push and changes you made. 
5. Run the GitHub action `Deploy dev AWS Environment`
6. To then destroy your deployment run the GitHub action `Destroy dev AWS Environment`

## Contact

Please contact <olaf.maennel@adelaide.edu.au> for any enquiries.
