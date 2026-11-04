The Hospital system is implemented by [OpenEMR][1] — a medical practice
management system that is open-source under the GPL (3.0). OpenEMR is certified
and used internationally in real clinics, making it ideal for simulating
hospitals in the CyberLab.

## 1. Setup

On your branch, do the following:

1. Add `hospital.yml` to `configs/deployment_config.yml` or to any lab configuration
2. Add `container_projects/deploy_hospital.yml` to `ansible/playbooks/plays_to_run.yml`

Push your changes to GitHub and [deploy](https://github.com/UAdelaide/CyberLab/wiki/Quickstart)!

*(As of 5 June 2026, it takes about 19 mins to deploy a working system)*

## 2. Usage

To access the OpenEMR web interface, you will need to know which port it is
exposed on:

```bash
kubectl get services -n applications -o go-template='{{range .items}}{{range.spec.ports}}{{if .nodePort}}{{if eq .name "http"}}{{.nodePort}}{{"\n"}}{{end}}{{end}}{{end}}{{end}}'
```

Now, on your development machine, you can forward the OpenEMR web interface
to your machine. (Make sure to replace `PORT` with the port above,
`OPENEMR_IP` with the IP address of the master node, and `USER@HOST` with your
local jumpbox details.)

```
ssh -i cyberlab-jumpbox-ssh-key.pem -L 8888:OPENEMR_IP:PORT -Nf USER@HOST
```

You should now be able to access OpenEMR at <http://localhost:8888>!

Credentials to OpenEMR are randomly generated.

  - **Username:** `admin`
  - **Password:** *output of the following command:*

    ```bash
    echo $(kubectl get secret openemr-credentials -n applications -o jsonpath='{.data.admin-pass}' | base64 --decode)
    ```

## 3. Contributors

Nugroho Isworo ([@isworo00][5]) added the Hospital system to the CyberLab.


[1]: https://www.open-emr.org/
[2]: https://ronin.uoa.cloud
[3]: https://github.com/UAdelaide/Cyberlab/wiki/Kubernetes
[4]: https://fluxcd.io/
[5]: https://github.com/isworo00
