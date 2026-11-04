# Power System Deployment Workflow

## Current Workflow

### 1. Build Target Group

The playbook:

1. run against the reviewed Power System target group
2. select the host or hosts that should run the standalone Power System service
3. optionally create a runtime group named `power_system_servers`

Deployment tasks run only on the Power System server host.

### 2. Prepare Operating System

The playbook:

1. gather facts from the target host
2. update the package cache
3. install base packages:
   - `ca-certificates`
   - `curl`
   - `gnupg`
   - `lsb-release`
   - `apt-transport-https`
   - `git`
4. install Docker Engine and the Docker Compose plugin
5. enable and start the Docker service
6. add `os_user` to the `docker` group

For Ubuntu hosts, this follows the Docker setup flow already used by similar
container deployment playbooks.

If Amazon Linux 2 support is required later, the playbook should add a separate
package-install block selected by `ansible_distribution`.

### 3. Prepare Project Directory

The playbook:

1. ensure the parent directory for `project_dir` exists
2. clone the CyberLab repository into `project_dir` when it is absent
3. fetch and reset the existing checkout when `project_dir` already exists
4. initialise sparse checkout
5. sparse-checkout only `containers/power_system`
6. checkout the requested `branch`
7. set ownership of `project_dir` to `os_user`

The workflow should clone the repository instead of copying local files, because
the existing deployment playbooks use the repository branch as the source of
truth for remote environments.

The playbook avoids a plain rerun of `git clone` into an existing non-empty directory and is
designed to be safe to run repeatedly.

### 4. Render Power System Configuration

The playbook renders `containers/power_system/config.yaml` from inventory variables so reviewers
can change runtime behavior without editing application code.

Current template path:

```text
ansible/playbooks/container_projects/power_system/config.yaml.j2
```

The base infrastructure config should only carry the values most likely to vary per deployment:

```yaml
power_system_port: 9003
power_system_required_load_kw: 80.0
power_system_input_timeout_s: 30.0
power_system_input_mode: realistic
power_system_feeder_default_interval_s: 10.0
power_system_dispatch_priority:
  - water0
  - gas0
  - battery0
power_system_run_smoke_test: false
core_system_run_smoke_test: true
core_system_smoke_retries: 24
core_system_smoke_delay_seconds: 5
```

The template still renders the full Power System runtime config. Low-frequency settings such as
cycle interval, auto-tick, subscription interval, dispatch policy id, battery minimum state of
charge, historian retention, and log limits are provided by template defaults unless inventory
overrides them.

`realistic` is the default input mode for integrated deployments. It reads the current Water, Gas,
and Battery input endpoints instead of starting a mock feeder. Set `power_system_input_mode` to
`normal`, `battery_supported`, `degraded`, or `outage` only when a fixed simulated feeder is needed
for a smoke test or manual demo.

If the config template changes, the playbook should restart the compose service.

### 5. Start the Service

The playbook:

1. run `docker compose down --remove-orphans` from
   `{{ project_dir }}/containers/power_system`
2. run `docker compose up -d --build` from the same directory
3. rely on the compose file's `restart: unless-stopped` setting for process
   recovery

This replaces the demo workflow's manual `nohup python3 main.py` step with a
managed container process.

Expected exposed port:

```text
9003
```

Expected internal health endpoint:

```text
http://localhost:9003/api/v1/health
```

### 6. Verify Deployment

The playbook:

1. wait for TCP port `power_system_port` on `127.0.0.1`
2. request `GET /api/v1/health`
3. fail if the health endpoint is not successful
4. confirm the health endpoint reports the rendered dispatch policy
5. request `GET /api/v1/contract`
6. confirm latest coordinator channels such as `DispatchPolicyId`,
   telemetry quality, source age, and dispatch acknowledgement state are
   present
7. print a short debug message showing the local service URL

Expected operator-facing URLs:

```text
http://<host>:9003/dashboard
http://<host>:9003/api/v1/health
```

### 7. Optional Smoke Test

The playbook includes an optional Power System-only smoke test after the health check. It submits
telemetry through the preferred JSON-RPC `currentData` path, so it validates the same protocol used
by cross-team service integration.

1. post water, gas, and battery telemetry to `/jsonrpc` with `method: currentData`
2. trigger a controller cycle through JSON-RPC `componentJsonApi.tick` on `power0`
3. confirm `power0` returns the rendered dispatch policy id
4. confirm water, gas, and battery telemetry quality are `GOOD`
5. confirm `power0` returns a valid mode:
   - `NORMAL`
   - `BATTERY_SUPPORTED`
   - `DEGRADED`
   - `OUTAGE`
6. acknowledge the active water and gas dispatch request through JSON-RPC
   `componentJsonApi.ackDispatch`
7. confirm aggregate dispatch acknowledgement moves from `PARTIAL` to
   `ACCEPTED`

This should be optional because some scenarios may want a clean initial state.

### 8. Deployed Core Systems Smoke Test

`ansible/playbooks/container_projects/core_system_smoke.yml` runs after Power, Battery, and Gas have
been deployed. It runs from the Power System server and validates the real service path:

1. wait for Power health, Gas heartbeat, and Battery backend health
2. confirm Gas has started the Power integration telemetry loop
3. keep Battery in `realistic` mode
4. recover Gas and publish fresh Gas telemetry
5. trigger Power through JSON-RPC `componentJsonApi.tick`
6. wait until Power sees `GasTelemetryQuality == GOOD` and `BatteryTelemetryQuality == GOOD`
7. wait until Gas and Battery services apply the Power dispatch through their own
   `componentJsonApi.ackDispatch` calls
8. confirm Power reports `GasDispatchAckState == APPLIED`,
   `BatteryDispatchAckState == APPLIED`, and aggregate `DispatchAckState == APPLIED`
9. confirm Gas `/api/integration_status` and Battery `/api/v1/state` recorded successful dispatch
   behavior

Set `core_system_run_smoke_test: false` to skip this deployed integration smoke. The retry controls
are `core_system_smoke_retries` and `core_system_smoke_delay_seconds`.

### 9. Register Playbook Batch

The Power System playbook is registered as its own batch. The deployed core system smoke is
registered in a later batch so it runs only after Power, Battery, and Gas deployment batches have
completed.

Current shape:

```yaml
batches:
  power_system:
    - container_projects/power_system/deploy_power_system.yml
  battery:
    - container_projects/battery/deploy_battery.yml
  gas:
    - container_projects/deploy_gas.yml
  core_system_smoke:
    - container_projects/core_system_smoke.yml
```

The Power System batch should only deploy the Power System team's own component. Cross-component
verification belongs in the later `core_system_smoke` batch.

## Follow-up Workflow Ideas

### Update Workflow

Recommended future path:

```text
ansible/playbooks/container_projects/power_system/update_power_system.yml
```

The update playbook should:

1. fetch the latest branch in `project_dir`
2. re-render `config.yaml`
3. rebuild and restart the compose service
4. run the same health check

### Destroy Workflow

Recommended future path:

```text
ansible/playbooks/container_projects/power_system/destroy_power_system.yml
```

The destroy playbook should:

1. run `docker compose down --remove-orphans`
2. optionally remove `project_dir`
3. leave Docker installed for reuse unless reviewers request full cleanup

## Remaining Decisions

The current deployment path has settled on Docker Compose, Ubuntu targets, templated config, an
optional smoke test, and a Power System-only batch. Remaining decisions are:

1. whether to add an update-only playbook for faster redeploys
2. whether to add a destroy-only playbook for service cleanup
3. whether Amazon Linux 2 support is needed for non-Power-System review environments

## Runtime Worker Notes

The Power System dashboard uses a Server-Sent Events stream for live channel values. The
container must not run Gunicorn as a single synchronous worker with no threads, because the
long-lived stream can occupy the only worker until Gunicorn reports a worker timeout. In local
integration testing this looked like repeated `OUTAGE` and `INPUT_TIMEOUT` messages because the
worker restarted and the in-memory live state was reinitialised.

The Docker image therefore starts Gunicorn with one process and multiple threads:

```bash
gunicorn -w 1 --threads 4 --timeout 120 --bind 0.0.0.0:9003 src.wsgi:APP
```

Deploy tests that include the dashboard should confirm that Battery telemetry continues to be
accepted while the dashboard is open and that the history/timedata views continue to refresh.

## Acceptance Criteria

The deployment workflow is accepted when:

1. a fresh Power System server can be deployed without manual SSH commands
2. the service survives reboot or Docker restart
3. `GET /api/v1/health` succeeds on port `9003`
4. the dashboard is reachable on the expected host and port once network access
   is provided by the surrounding environment
5. Ansible exits with `failed=0` and `unreachable=0`
6. rerunning the playbook is safe and results in the same running service
