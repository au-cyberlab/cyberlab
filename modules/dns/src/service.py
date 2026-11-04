from kafka import KafkaClient, KafkaConsumer, KafkaProducer
from time import sleep
from sys import exit
from systemd.daemon import notify
import os

# change this to environment variable that we can pass in
server = "server.kafka.lab:32000"

def process_message(message):
    """
    A function to parse Kafka Messages for the DNS server

    Returns (type, object) for the record to add
    """

if __name__=="__main__":
    consumer = KafkaConsumer(
        bootstrap_server=server,
        client_id="dns_server",
        auto_offset_reset="latest",
        enable_auto_commit=True
    )
    connected = consumer.bootstrap_connected()
    max_retries = 10
    timeout = 10
    message_timeout = 60 # the period over which messages should be checked.

    # connect to kafka
    print ("Connecting to Kafka Server...")

    while not connected:
        connected = consumer.bootstrap_connected()
        max_retries -= 1
        print("Failed to connect to Kafka Server. Trying again in 10 seconds...")
        sleep(10)

    notify("READY=1") # let the system daemon know that the service is ready

    print (f"Connected to Kafka Server at {server}")

    while True:
        print("Fetching messages...")
        messages = consumer.poll(timeout_ms = 1000)
        if messages:
            print(f"Fetched {len(messages.keys())} messages from Kafka.")
        else:
            print("Consumer didn't find any messages.")
        for message in messages:
            process_message(message)
            # code to process messages goes here
        sleep(message_timeout)
