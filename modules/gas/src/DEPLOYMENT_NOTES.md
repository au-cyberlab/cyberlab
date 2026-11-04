# Gas system deployment notes

The gas subsystem is deployed as a Docker container on the CyberLab gas host.

This branch does not keep the full OpenPLC_v3 source directly. Instead, the gas-specific files are kept in containers/gas-system/gas_overlay/.

During deployment, the gas playbook clones a clean OpenPLC_v3 repository, copies the gas overlay files into it, builds the Docker image, starts the container, and tests the API.

## Deployment flow

1. Clone the CyberLab repository.
2. Check out the gas branch.
3. Clone a clean OpenPLC_v3 repository.
4. Copy containers/gas-system/gas_overlay/ into the OpenPLC folder.
5. Build the gas Docker image.
6. Start the gas container.
7. Test the API endpoints.

## Ports

Inside the gas server:

- 5001 = gas API and UI
- 1502 = Modbus / OpenPLC communication
- 43628 = OpenPLC runtime support

For local browser access from a laptop, use SSH port forwarding, for example:

```bash
ssh -L 5002:<gas-server-ip>:5001 <jumpbox-user>@<jumpbox-ip>
```

Then open:

http://localhost:5002

localhost:5002 is only the local SSH tunnel. The actual gas service is running on the CyberLab gas server on port 5001.

## API checks

After deployment, the main checks are:

curl -s http://localhost:5001/api/heartbeat
curl -s -X POST http://localhost:5001/api/simulate
curl -s http://localhost:5001/api/gas_status
docker ps
