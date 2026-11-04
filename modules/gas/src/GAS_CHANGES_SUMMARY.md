# Gas system changes summary

This file is a short summary of the main gas subsystem files.

The gas system used to sit inside the OpenPLC_v3 folder. I changed the structure so the branch does not need to keep the full OpenPLC source code. The gas-specific files are now kept in `containers/gas-system/gas_overlay/`.

During deployment, the playbook pulls a clean OpenPLC repo first, then copies these gas files into it before building the Docker image.

## Main files

`gas_overlay/Dockerfile.gas`

This is the Dockerfile for building the gas system container. It uses the OpenPLC source code, installs the needed dependencies, compiles the gas PLC program, and prepares the runtime.

`gas_overlay/webserver/gas_handler.py`

This is the main bridge between the backend and OpenPLC. It sends gas values to OpenPLC through Modbus, reads the result back, and prepares the gas status and power output data.

`gas_overlay/webserver/ui_server.py`

This starts the Flask API and the UI server. It provides the API endpoints used by the browser page, such as heartbeat, simulate, gas status, and state control.

`gas_overlay/webserver/st_files/gas_control.st`

This is the PLC logic for the gas subsystem. It turns the gas input value into a gas state and power output result.

`gas_overlay/webserver/index.html`
`gas_overlay/webserver/script.js`
`gas_overlay/webserver/style.css`

These are the simple UI files. They show the gas status, gas value, power output, heartbeat, system reason, buttons, and recent events.

`gas_overlay/webserver/start_gas_system.sh`

This starts the OpenPLC runtime and then starts the Flask API/UI server.

`gas_overlay/webserver/scripts/compile_program_gas.sh`

This script compiles the gas PLC program during the Docker build.

`gas_overlay/webserver/core/`

These files are small OpenPLC support changes needed for the minimal gas build. They help the clean OpenPLC source build with the gas system files.

## Deployment change

The main deployment file is:

`ansible/playbooks/container_projects/deploy_gas.yml`

The playbook now clones CyberLab, checks out the gas branch, clones a clean OpenPLC repo, copies `gas_overlay` into it, builds the Docker image, starts the container, and tests the API.

The main reason for this change is to keep the branch smaller and easier to review. The branch now keeps my gas-specific files instead of storing the whole OpenPLC_v3 folder.
