from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from typing import Any
from urllib import request
from urllib.parse import urlparse


def _utc_timestamp() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _jsonrpc_request(
    *,
    host: str,
    request_id: str,
    method: str,
    params: dict[str, Any],
) -> dict[str, Any]:
    parsed_host = urlparse(host)
    if parsed_host.scheme not in {"http", "https"}:
        msg = "Host must use http or https."
        raise ValueError(msg)

    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params,
        }
    ).encode("utf-8")
    http_request = request.Request(  # noqa: S310
        f"{host.rstrip('/')}/jsonrpc",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with request.urlopen(http_request, timeout=5) as response:  # noqa: S310
        return json.loads(response.read().decode("utf-8"))


def send_telemetry(
    *,
    host: str,
    component_id: str,
    available_power_kw: float,
    faulted: bool,
) -> dict[str, Any]:
    timestamp = _utc_timestamp()
    if component_id == "battery0":
        params: dict[str, Any] = {
            "battery0/Status": "ONLINE",
            "battery0/StateOfChargePct": 80.0,
            "battery0/AvailableDischargeKw": available_power_kw,
            "battery0/AvailableChargeKw": 0.0,
            "battery0/SupportAvailable": not faulted,
            "battery0/Faulted": faulted,
            "battery0/LastUpdateTs": timestamp,
        }
    else:
        params = {
            f"{component_id}/Status": "ONLINE",
            f"{component_id}/AvailablePowerKw": available_power_kw,
            f"{component_id}/Faulted": faulted,
            f"{component_id}/LastUpdateTs": timestamp,
        }

    return _jsonrpc_request(
        host=host,
        request_id=f"{component_id}-telemetry-{timestamp}",
        method="currentData",
        params=params,
    )


def read_power_channels(*, host: str) -> dict[str, Any]:
    return _jsonrpc_request(
        host=host,
        request_id=f"power-read-{_utc_timestamp()}",
        method="componentJsonApi",
        params={
            "componentId": "power0",
            "payload": {
                "method": "getChannels",
                "params": {},
            },
        },
    )


def ack_dispatch(
    *,
    host: str,
    component_id: str,
    dispatch_request_id: str,
    status: str,
) -> dict[str, Any]:
    return _jsonrpc_request(
        host=host,
        request_id=f"{component_id}-ack-{_utc_timestamp()}",
        method="componentJsonApi",
        params={
            "componentId": component_id,
            "payload": {
                "method": "ackDispatch",
                "params": {
                    "dispatchRequestId": dispatch_request_id,
                    "status": status,
                },
            },
        },
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Send CyberLab Power System JSON-RPC conformance messages."
    )
    parser.add_argument("--host", default="http://localhost:9003")
    parser.add_argument("--component", choices=["water0", "gas0", "battery0"], required=True)
    parser.add_argument("--available-power-kw", type=float, default=50.0)
    parser.add_argument("--faulted", action="store_true")
    parser.add_argument("--ack-dispatch-id")
    parser.add_argument("--ack-status", choices=["ACCEPTED", "APPLIED", "REJECTED"])
    args = parser.parse_args()

    if args.ack_dispatch_id:
        response = ack_dispatch(
            host=args.host,
            component_id=args.component,
            dispatch_request_id=args.ack_dispatch_id,
            status=args.ack_status or "ACCEPTED",
        )
    else:
        response = send_telemetry(
            host=args.host,
            component_id=args.component,
            available_power_kw=args.available_power_kw,
            faulted=args.faulted,
        )

    print(json.dumps(response, indent=2, sort_keys=True))  # noqa: T201


if __name__ == "__main__":
    main()
