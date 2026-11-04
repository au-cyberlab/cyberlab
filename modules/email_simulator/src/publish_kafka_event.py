"""
Publish one CyberLab-style JSON event to Kafka for testing.

This helper is used to test the email simulator Kafka integration.
By default it publishes examples/kafka_event.example.json to the topic configured
in email_simulator_config.json.
"""

import argparse
import json
from pathlib import Path

from kafka import KafkaProducer


DEFAULT_CONFIG_FILE = Path(__file__).with_name("email_simulator_config.json")
DEFAULT_EVENT_FILE = Path(__file__).parent / "examples" / "kafka_event.example.json"


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def parse_args():
    parser = argparse.ArgumentParser(
        description="Publish a CyberLab-style JSON event to Kafka."
    )
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG_FILE),
        help=f"Path to email simulator config file. Default: {DEFAULT_CONFIG_FILE}",
    )
    parser.add_argument(
        "--event-file",
        default=str(DEFAULT_EVENT_FILE),
        help=f"Path to JSON event file. Default: {DEFAULT_EVENT_FILE}",
    )
    parser.add_argument(
        "--bootstrap-servers",
        default="",
        help="Kafka bootstrap servers. Overrides the config file value.",
    )
    parser.add_argument(
        "--topic",
        default="",
        help="Kafka topic. Overrides the config file value.",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    event = load_json(args.event_file)

    config_path = Path(args.config)
    config = {}

    if config_path.exists():
        config = load_json(config_path)
    elif not (args.bootstrap_servers and args.topic):
        raise FileNotFoundError(
            f"Config file not found: {config_path}. "
            "Create email_simulator_config.json from examples/email_simulator_config.example.json "
            "or pass --bootstrap-servers and --topic directly."
        )

    kafka_config = config.get("kafka", {})
    bootstrap_servers = args.bootstrap_servers or kafka_config.get("bootstrap_servers")
    topic = args.topic or kafka_config.get("topic")

    if not bootstrap_servers:
        raise ValueError("Kafka bootstrap servers are missing")
    if not topic:
        raise ValueError("Kafka topic is missing")

    producer = KafkaProducer(
        bootstrap_servers=bootstrap_servers,
        value_serializer=lambda value: json.dumps(value).encode("utf-8"),
    )

    future = producer.send(topic, event)
    result = future.get(timeout=10)

    producer.flush()
    producer.close()

    print(f"Sent event file: {args.event_file}")
    print(f"Topic: {result.topic}")
    print(f"Partition: {result.partition}")
    print(f"Offset: {result.offset}")


if __name__ == "__main__":
    main()
