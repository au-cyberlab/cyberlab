from flask import Flask, jsonify, request, send_from_directory
from gas_handler import handle_get, handle_post, start_power_telemetry_loop

app = Flask(__name__)


@app.route("/")
def index():
    return send_from_directory("ui", "index.html")


@app.route("/style.css")
def style():
    return send_from_directory("ui", "style.css")


@app.route("/script.js")
def script():
    return send_from_directory("ui", "script.js")


@app.route("/api/heartbeat", methods=["GET"])
def api_heartbeat():
    return jsonify(handle_get("heartbeat", {}))


@app.route("/api/gas_state", methods=["GET"])
def api_gas_state():
    return jsonify(handle_get("gas_state", {}))


@app.route("/api/gas_status", methods=["GET"])
def api_gas_status():
    return jsonify(handle_get("gas_status", {}))


@app.route("/api/outgoing_messages", methods=["GET"])
def api_outgoing_messages():
    return jsonify(handle_get("outgoing_messages", {}))


@app.route("/api/simulate", methods=["POST"])
def api_simulate():
    return jsonify(handle_post("simulate", {}))


@app.route("/api/gas_set", methods=["POST"])
def api_gas_set():
    data = request.get_json() or {}
    return jsonify(handle_post("gas_set", data))


@app.route("/api/recover", methods=["POST"])
def api_recover():
    return jsonify(handle_post("recover", {}))


@app.route("/api/power_down", methods=["POST"])
def api_power_down():
    return jsonify(handle_post("power_down", {}))


@app.route("/api/external_update", methods=["POST"])
def api_external_update():
    data = request.get_json() or {}
    return jsonify(handle_post("external_update", data))


@app.route("/api/integration_status", methods=["GET"])
def api_integration_status():
    return jsonify(handle_get("integration_status", {}))


@app.route("/api/send_to_power", methods=["POST"])
def api_send_to_power():
    data = request.get_json() or {}
    return jsonify(handle_post("send_to_power", data))


start_power_telemetry_loop()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5001, debug=True)
