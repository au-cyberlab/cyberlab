"""
Email Simulation MVP for CyberLab.

This rule-based prototype uses simulated CyberLab-style events and generates
email notifications from supported event types.

Sprint 4 update:
- Keeps console/JSON output as a safe fallback.
- Adds optional SMTPS sending through the existing CyberLab Mailcow email system.
- Adds optional basic IMAPS inbox checking for receive/read testing.
- SMTP/IMAP/recipient details are configured through a local JSON config file.
"""

import argparse
from copy import deepcopy
import imaplib
import json
import smtplib
import ssl
from datetime import datetime, timezone

try:
    from kafka import KafkaConsumer
except ImportError:
    KafkaConsumer = None
from email.message import EmailMessage
from pathlib import Path
from uuid import uuid4


SCRIPT_DIR = Path(__file__).resolve().parent
OUTPUT_FILE = SCRIPT_DIR / "generated_emails.json"
DEFAULT_CONFIG_FILE = SCRIPT_DIR / "email_simulator_config.json"
EXAMPLE_CONFIG_FILE = SCRIPT_DIR / "examples" / "email_simulator_config.example.json"


def parse_args():
    """Parse command-line options."""
    parser = argparse.ArgumentParser(
        description="Generate CyberLab email simulator demo messages."
    )
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG_FILE),
        help=f"Path to JSON config file. Default: {DEFAULT_CONFIG_FILE}",
    )
    parser.add_argument(
        "--mode",
        choices=["demo", "kafka"],
        default="demo",
        help="Run with built-in demo events or consume events from Kafka.",
    )
    parser.add_argument(
        "--max-events",
        type=int,
        default=0,
        help="Maximum Kafka events to process before exiting. Use 0 to keep listening.",
    )
    parser.add_argument(
        "--event-file",
        default="",
        help="Path to a single CyberLab-style JSON event file for local testing.",
    )
    return parser.parse_args()


def resolve_config_path(config_path):
    """Resolve a config path from cwd first, then the simulator directory."""
    path = Path(config_path).expanduser()

    if path.is_absolute():
        return path

    cwd_path = Path.cwd() / path

    if cwd_path.exists():
        return cwd_path

    script_path = SCRIPT_DIR / path

    if script_path.exists():
        return script_path

    return cwd_path


def merge_config(defaults, overrides):
    """Recursively merge user config values over safe defaults."""
    merged = deepcopy(defaults)

    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_config(merged[key], value)
        else:
            merged[key] = value

    return merged


def config_bool(value):
    """Convert JSON config values to booleans."""
    if isinstance(value, bool):
        return value

    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}

    return bool(value)


def config_int(value, field_name):
    """Convert JSON config values to integers with a clear error."""
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be an integer") from exc


def normalize_config(config):
    """Normalize merged config values used by the simulator."""
    config["smtp"]["enabled"] = config_bool(config["smtp"].get("enabled"))
    config["smtp"]["tls_server_name"] = (
        config["smtp"].get("tls_server_name") or config["smtp"].get("host", "")
    )
    config["smtp"]["port"] = config_int(config["smtp"].get("port"), "smtp.port")

    if not config["smtp"].get("sender"):
        config["smtp"]["sender"] = config["smtp"].get("username", "")

    config["imap"]["enabled"] = config_bool(config["imap"].get("enabled"))
    config["imap"]["tls_server_name"] = (
        config["imap"].get("tls_server_name") or config["imap"].get("host", "")
    )
    config["imap"]["port"] = config_int(config["imap"].get("port"), "imap.port")
    config["imap"]["limit"] = max(
        0,
        config_int(config["imap"].get("limit"), "imap.limit"),
    )

    kafka_config = config.get("kafka", {})
    kafka_config["poll_timeout_ms"] = max(
        100,
        config_int(kafka_config.get("poll_timeout_ms"), "kafka.poll_timeout_ms"),
    )
    config["kafka"] = kafka_config

    return config


def load_json_config(config_path):
    """Load a JSON config file and ensure it contains an object."""
    raw_config = json.loads(Path(config_path).read_text(encoding="utf-8"))

    if not isinstance(raw_config, dict):
        raise ValueError(f"Config file must contain a JSON object: {config_path}")

    return raw_config


def load_config(config_path):
    """Load JSON config from the configured runtime config file."""
    resolved_config_path = resolve_config_path(config_path)

    if not resolved_config_path.exists():
        raise FileNotFoundError(
            f"Config file not found: {resolved_config_path}. "
            f"Create one from {EXAMPLE_CONFIG_FILE}."
        )

    config = load_json_config(resolved_config_path)
    return normalize_config(config), resolved_config_path


def make_event(message_type, source, target, payload, correlation_id=None):
    """Create a simulated CyberLab-style event envelope."""
    return {
        "schema_version": "1.0",
        "message_type": message_type,
        "source": source,
        "target": target,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event_id": str(uuid4()),
        "correlation_id": correlation_id,
        "payload": payload,
    }


def get_demo_events():
    """Return simulated events for the MVP demo."""
    return [
        make_event(
            message_type="power.output",
            source="power",
            target="all",
            payload={
                "status": "offline",
                "total_power_available": 0.0,
                "battery_power_used": 0.0,
                "unit": "kW",
                "source_breakdown": {
                    "water": 0.0,
                    "gas": 0.0,
                    "battery": 0.0,
                },
                "demand": 100.0,
                "battery_charge_level": 0.0,
                "unserved_power": 100.0,
                "reason": "INPUT_TIMEOUT",
            },
        ),
        make_event(
            message_type="power.output",
            source="power",
            target="all",
            payload={
                "status": "degraded",
                "total_power_available": 60.0,
                "battery_power_used": 10.0,
                "unit": "kW",
                "source_breakdown": {
                    "water": 30.0,
                    "gas": 20.0,
                    "battery": 10.0,
                },
                "demand": 100.0,
                "battery_charge_level": 70.0,
                "unserved_power": 40.0,
                "reason": "GENERATION_SHORTFALL",
            },
        ),
        make_event(
            message_type="power.output",
            source="power",
            target="all",
            payload={
                "status": "online",
                "total_power_available": 120.0,
                "battery_power_used": 0.0,
                "unit": "kW",
                "source_breakdown": {
                    "water": 60.0,
                    "gas": 60.0,
                    "battery": 0.0,
                },
                "demand": 100.0,
                "battery_charge_level": 80.0,
                "unserved_power": 0.0,
                "reason": "RECOVERY",
            },
        ),
        make_event(
            message_type="maintenance.reminder",
            source="orchestrator",
            target="email_simulator",
            payload={
                "service": "Network Maintenance Window",
                "date": "2026-05-01",
                "time": "14:30",
                "affected_system": "hospital",
            },
        ),
        make_event(
            message_type="system.log",
            source="integration-test",
            target="email_simulator",
            payload={
                "message": "This event is included to test unsupported event handling."
            },
        ),
    ]


EMAIL_TEMPLATES = {
    "power_outage": {
        "subject": "Power outage detected for CyberLab services",
        "body": (
            "Hello CyberLab Team,\n\n"
            "A simulated power outage event has been detected.\n\n"
            "Status: {status}\n"
            "Reason: {reason}\n"
            "Total available power: {total_power_available} {unit}\n"
            "Required demand: {demand} {unit}\n"
            "Unserved power: {unserved_power} {unit}\n\n"
            "This email was generated by the CyberLab email simulator.\n"
        ),
    },
    "power_degraded": {
        "subject": "Power system degraded warning",
        "body": (
            "Hello CyberLab Team,\n\n"
            "The simulated power system is currently running in degraded mode.\n\n"
            "Status: {status}\n"
            "Reason: {reason}\n"
            "Total available power: {total_power_available} {unit}\n"
            "Battery power used: {battery_power_used} {unit}\n"
            "Battery charge level: {battery_charge_level}%\n"
            "Unserved power: {unserved_power} {unit}\n\n"
            "Please monitor the affected services.\n"
        ),
    },
    "power_recovery": {
        "subject": "Power system recovered",
        "body": (
            "Hello CyberLab Team,\n\n"
            "The simulated power system has recovered.\n\n"
            "Status: {status}\n"
            "Reason: {reason}\n"
            "Total available power: {total_power_available} {unit}\n"
            "Required demand: {demand} {unit}\n"
            "Unserved power: {unserved_power} {unit}\n\n"
            "CyberLab services can be treated as restored for this scenario.\n"
        ),
    },
    "maintenance_reminder": {
        "subject": "Reminder: {service} on {date} at {time}",
        "body": (
            "Hello CyberLab Team,\n\n"
            "This is a simulated reminder for an upcoming maintenance event.\n\n"
            "Service: {service}\n"
            "Date: {date}\n"
            "Time: {time}\n"
            "Affected system: {affected_system}\n\n"
            "This email was generated by the CyberLab email simulator.\n"
        ),
    },
}


def decide_email_action(event):
    """
    Decide whether a simulated event should generate an email.

    Returns a dictionary containing the decision and selected template.
    """
    message_type = event.get("message_type")
    payload = event.get("payload", {})

    if message_type == "power.output":
        status = payload.get("status")

        if status == "offline":
            return {
                "should_generate": True,
                "template_name": "power_outage",
                "reason": "Power system is offline",
            }

        if status == "degraded":
            return {
                "should_generate": True,
                "template_name": "power_degraded",
                "reason": "Power system is degraded",
            }

        if status == "online":
            return {
                "should_generate": True,
                "template_name": "power_recovery",
                "reason": "Power system has recovered",
            }

    if message_type == "maintenance.reminder":
        return {
            "should_generate": True,
            "template_name": "maintenance_reminder",
            "reason": "Maintenance reminder event",
        }

    return {
        "should_generate": False,
        "template_name": None,
        "reason": f"No template for message type '{message_type}'",
    }


def resolve_recipients_file(recipients_file, config_path):
    """Resolve a recipients file relative to config, script dir, or cwd."""
    path = Path(recipients_file).expanduser()

    if path.is_absolute():
        return path

    candidates = [
        config_path.parent / path,
        SCRIPT_DIR / path,
        Path.cwd() / path,
    ]

    for candidate in candidates:
        if candidate.exists():
            return candidate

    return candidates[0]


def get_recipients(config, config_path):
    """Read email recipients from config or a txt file."""
    recipients_config = config.get("recipients", {})
    recipients_file = recipients_config.get("file")

    if recipients_file:
        path = resolve_recipients_file(recipients_file, config_path)

        if not path.exists():
            raise FileNotFoundError(f"Recipients file not found: {path}")

        recipients = []

        for line in path.read_text(encoding="utf-8").splitlines():
            recipient = line.strip()

            if not recipient or recipient.startswith("#"):
                continue

            recipients.append(recipient)

        if not recipients:
            raise ValueError(f"Recipients file has no valid email addresses: {path}")

        return recipients

    return [recipients_config["single"]]


def generate_email(event, template_name, recipient_emails):
    """Generate email content from a selected template and event payload."""
    template = EMAIL_TEMPLATES[template_name]
    payload = event["payload"]

    return {
        "source_event_id": event["event_id"],
        "source_message_type": event["message_type"],
        "source": event["source"],
        "target": event["target"],
        "template_name": template_name,
        "recipient_email": ", ".join(recipient_emails),
        "recipient_emails": recipient_emails,
        "subject": template["subject"].format(**payload),
        "body": template["body"].format(**payload),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "send_status": "not_attempted",
        "send_error": None,
    }


def print_email(email_data):
    """Print a generated email in a readable format."""
    print("=" * 70)
    print(f"Template: {email_data['template_name']}")
    print(f"To: {email_data['recipient_email']}")
    print(f"Subject: {email_data['subject']}")
    print("Body:")
    print(email_data["body"])
    print("=" * 70)


def save_results(generated_emails, output_file=OUTPUT_FILE):
    """Save generated emails to a JSON file."""
    output_path = Path(output_file)
    output_path.write_text(
        json.dumps(generated_emails, indent=2),
        encoding="utf-8",
    )
    return output_path


class SMTPSClient(smtplib.SMTP_SSL):
    """SMTPS client that can connect to one host and verify another TLS name."""

    def __init__(self, *args, tls_server_name=None, **kwargs):
        self.tls_server_name = tls_server_name
        super().__init__(*args, **kwargs)

    def _get_socket(self, host, port, timeout):
        if self.debuglevel > 0:
            self._print_debug("connect:", (host, port))

        new_socket = smtplib.SMTP._get_socket(self, host, port, timeout)
        return self.context.wrap_socket(
            new_socket,
            server_hostname=self.tls_server_name or host,
        )


class IMAPSClient(imaplib.IMAP4_SSL):
    """IMAPS client that can connect to one host and verify another TLS name."""

    def __init__(self, *args, tls_server_name=None, **kwargs):
        self.tls_server_name = tls_server_name
        super().__init__(*args, **kwargs)

    def _create_socket(self, timeout):
        sock = imaplib.IMAP4._create_socket(self, timeout)
        return self.ssl_context.wrap_socket(
            sock,
            server_hostname=self.tls_server_name or self.host,
        )


def validate_smtp_config(config):
    """Return a list of missing SMTPS settings."""
    required = ["host", "username", "password"]
    return [name for name in required if not config.get(name)]


def send_email_smtps(email_data, config):
    """Send one generated email through SMTPS."""
    missing = validate_smtp_config(config)

    if missing:
        raise ValueError(f"Missing SMTPS configuration: {', '.join(missing)}")

    message = EmailMessage()
    message["From"] = config.get("sender") or config["username"]
    message["To"] = ", ".join(
        email_data.get("recipient_emails", [email_data["recipient_email"]])
    )
    message["Subject"] = email_data["subject"]
    message.set_content(email_data["body"])

    ssl_context = ssl.create_default_context()
    connect_host = config.get("connect_host") or config["host"]
    tls_server_name = config.get("tls_server_name") or config["host"]

    with SMTPSClient(
        connect_host,
        config["port"],
        context=ssl_context,
        tls_server_name=tls_server_name,
    ) as server:
        server.login(config["username"], config["password"])
        server.send_message(message)


def validate_imap_config(config):
    """Return a list of missing IMAPS settings."""
    required = ["host", "username", "password"]
    return [name for name in required if not config.get(name)]


def read_inbox_imaps(config):
    """Read basic information for recent inbox messages through IMAPS."""
    missing = validate_imap_config(config)

    if missing:
        raise ValueError(f"Missing IMAPS configuration: {', '.join(missing)}")

    print("\nChecking inbox through IMAPS...")

    ssl_context = ssl.create_default_context()
    connect_host = config.get("connect_host") or config["host"]
    tls_server_name = config.get("tls_server_name") or config["host"]

    with IMAPSClient(
        connect_host,
        config["port"],
        ssl_context=ssl_context,
        tls_server_name=tls_server_name,
    ) as mailbox:
        mailbox.login(config["username"], config["password"])
        mailbox.select(config["mailbox"])

        status, data = mailbox.search(None, "ALL")

        if status != "OK":
            print("Could not search inbox.")
            return []

        message_ids = data[0].split()
        limit = config["limit"]
        recent_ids = message_ids[-limit:] if limit else []

        inbox_summary = []

        for message_id in recent_ids:
            status, msg_data = mailbox.fetch(message_id, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")

            if status != "OK" or not msg_data or not msg_data[0]:
                continue

            header_text = msg_data[0][1].decode("utf-8", errors="replace")
            inbox_summary.append(header_text.strip())

        mailbox.logout()

    if not inbox_summary:
        print("Inbox check completed. No messages found.")
        return []

    print(f"Inbox check completed. Found {len(inbox_summary)} recent message(s):")

    for item in inbox_summary:
        print("-" * 70)
        print(item)

    return inbox_summary


def run_pipeline(events, config, config_path):
    """Run the email simulation pipeline for all demo events."""
    generated_emails = []
    smtp_config = config["smtp"]
    recipient_emails = get_recipients(config, config_path)

    if smtp_config["enabled"]:
        print("SMTPS sending is enabled.")
    else:
        print("SMTPS sending is disabled. Emails will only be printed and saved to JSON.")

    for event in events:
        print(f"\nProcessing event: {event['message_type']} from {event['source']}")

        decision = decide_email_action(event)

        if not decision["should_generate"]:
            print(f"Skipped: {decision['reason']}")
            continue

        email_data = generate_email(
            event,
            decision["template_name"],
            recipient_emails,
        )
        print_email(email_data)

        if smtp_config["enabled"]:
            try:
                send_email_smtps(email_data, smtp_config)
                email_data["send_status"] = "sent"
                print(f"Sent through SMTPS to {email_data['recipient_email']}")
            except Exception as exc:
                email_data["send_status"] = "failed"
                email_data["send_error"] = str(exc)
                print(f"SMTPS send failed: {exc}")

        generated_emails.append(email_data)

    return generated_emails


def decode_kafka_event(message):
    """Decode a Kafka message value into a CyberLab-style event dictionary."""
    raw_value = message.value

    if isinstance(raw_value, bytes):
        raw_value = raw_value.decode("utf-8")

    event = json.loads(raw_value)

    if not isinstance(event, dict):
        raise ValueError("Kafka message value must be a JSON object")

    required_fields = ["message_type", "source", "target", "payload"]

    for field in required_fields:
        if field not in event:
            raise ValueError(f"Kafka event is missing required field: {field}")

    if "event_id" not in event:
        event["event_id"] = str(uuid4())

    if "timestamp" not in event:
        event["timestamp"] = datetime.now(timezone.utc).isoformat()

    if "schema_version" not in event:
        event["schema_version"] = "1.0"

    if "correlation_id" not in event:
        event["correlation_id"] = None

    return event


def load_event_file(event_file):
    """Load one CyberLab-style event from a local JSON file."""
    path = Path(event_file).expanduser()

    if not path.is_absolute():
        path = Path.cwd() / path

    event = json.loads(path.read_text(encoding="utf-8"))

    if not isinstance(event, dict):
        raise ValueError("Event file must contain a JSON object")

    required_fields = ["message_type", "source", "target", "payload"]

    for field in required_fields:
        if field not in event:
            raise ValueError(f"Event file is missing required field: {field}")

    if "event_id" not in event:
        event["event_id"] = str(uuid4())

    if "timestamp" not in event:
        event["timestamp"] = datetime.now(timezone.utc).isoformat()

    if "schema_version" not in event:
        event["schema_version"] = "1.0"

    if "correlation_id" not in event:
        event["correlation_id"] = None

    return event


def run_kafka_pipeline(config, config_path, max_events=0):
    """Consume Kafka events and process matching events through the email pipeline."""
    if KafkaConsumer is None:
        raise ImportError(
            "kafka-python is required for Kafka mode. "
            "Install it with: pip install kafka-python==2.3.0"
        )

    kafka_config = config["kafka"]
    topic = kafka_config["topic"]

    consumer = KafkaConsumer(
        topic,
        bootstrap_servers=kafka_config["bootstrap_servers"],
        client_id=kafka_config["client_id"],
        group_id=kafka_config["group_id"],
        auto_offset_reset=kafka_config["auto_offset_reset"],
        enable_auto_commit=True,
    )

    print(
        f"Listening for Kafka events on topic '{topic}' "
        f"from {kafka_config['bootstrap_servers']}"
    )

    generated_emails = []
    processed_count = 0

    while True:
        messages = consumer.poll(timeout_ms=kafka_config["poll_timeout_ms"])

        for topic_partition, records in messages.items():
            for message in records:
                try:
                    event = decode_kafka_event(message)
                except Exception as exc:
                    print(f"Skipped invalid Kafka message: {exc}")
                    continue

                batch_results = run_pipeline([event], config, config_path)
                generated_emails.extend(batch_results)
                processed_count += 1

                if max_events and processed_count >= max_events:
                    consumer.close()
                    return generated_emails

        if max_events and processed_count >= max_events:
            break

    consumer.close()
    return generated_emails


def main():
    """Run the email simulator."""
    args = parse_args()
    config, config_path = load_config(args.config)

    if args.event_file:
        event = load_event_file(args.event_file)
        generated_emails = run_pipeline([event], config, config_path)
    elif args.mode == "kafka":
        generated_emails = run_kafka_pipeline(config, config_path, args.max_events)
    else:
        events = get_demo_events()
        generated_emails = run_pipeline(events, config, config_path)

    output_path = save_results(generated_emails)

    print(
        f"\nSaved {len(generated_emails)} generated email(s) "
        f"to: {output_path.resolve()}"
    )

    imap_config = config["imap"]

    if imap_config["enabled"]:
        try:
            read_inbox_imaps(imap_config)
        except Exception as exc:
            print(f"IMAPS inbox check failed: {exc}")


if __name__ == "__main__":
    main()
