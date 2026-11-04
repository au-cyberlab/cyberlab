from dotenv import load_dotenv
from flask import Flask, request, send_from_directory
import os
import requests

app = Flask(__name__)
port = 8000
url = "ansible.lab"

@app.route("/")
def index():
	return send_from_directory("web", "index.html")

@app.route("/docs")
def docs():
	return send_from_directory("web", "docs.html")

@app.route("/styles/<css>")
def styles(css):
	css = css.replace("../", "")
	return send_from_directory("web/styles", css)

@app.route("/request_key", methods=["POST"])
def request_key():
	body = request.get_json()
	response = requests.post(
				url=f"http://{url}:{port}/generate_key",
				json=body,
				headers={
						"Authorization": f"Bearer {os.getenv('API_KEY', '')}",
						"Content-Type": "application/json"
					}
				)
	return_body = response.json();
	return_body["pub_ip"] = os.getenv("PUBLIC_IP", "")
	return return_body;
