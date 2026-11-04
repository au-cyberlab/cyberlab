from flask import Flask, jsonify, request
import redis
import random
import string
from werkzeug.exceptions import BadRequest, Unauthorized, InternalServerError, NotFound, ServiceUnavailable
import subprocess
import os
from pathlib import Path

def gen_key(length = 32):
	chars = string.ascii_letters + string.digits
	return "".join(random.choice(chars) for _ in range(length))

api_key = os.getenv("API_KEY", gen_key())

with open(".env", "w+") as f:
	f.write(f"API_KEY={api_key}\n");

app = Flask(__name__)
working_dir = Path("/home/<OS>/wg")
working_dir.mkdir(exist_ok=True)
ext_peer_count = 0;

@app.errorhandler(BadRequest)
def badRequest(e):
	response = {
		"message": "The request provided was malformed"
	}
	return response, 400

@app.errorhandler(Unauthorized)
def unauthorized(e):
	response = {
		"message": "The API Key was either not found or malformed"
	}
	return response, 401

@app.errorhandler(NotFound)
def notFound(e):
	response = {
		"message": "The requested resource was not found"
	}
	return response, 404

@app.errorhandler(InternalServerError)
def internalServerError(e):
	response = {
		"message": "The server encountered an issue"
	}
	return response, 500

@app.errorhandler(ServiceUnavailable)
def serviceUnavailable(e):
	response = {
		"message": "The service is temporarily unavailable. Please try again later"
	}
	return response, 503

app.register_error_handler(400, badRequest)
app.register_error_handler(401, unauthorized)
app.register_error_handler(404, notFound)
app.register_error_handler(500, internalServerError)

@app.route("/")
def base():
	return jsonify({
		"description": "Cyberlab Credentials API"
	})

@app.route("/generate_key", methods=["POST"])
def generate_key():
	global ext_peer_count
	r = redis.Redis(host='localhost', port=6379, decode_responses=True)
	auth_header = request.headers.get("Authorization")
	if auth_header != f"Bearer {api_key}":
		raise Unauthorized
	pubkey = os.getenv("WG_PUBKEY", "")
	if pubkey == "":
		raise ServiceUnavailable
	req_pass = request.get_json().get("password", "")
	data = {}
	key = ""
	for key in r.scan_iter(match="wireguard-keys:*"):
		lock = f"lock:{key}"

		if r.exists(lock):
			continue

		data = r.getall(key)
		if data["password"] == req_pass:
			if data["retrieved"]:
				data = {}
				continue
			with r.lock(lock):
				data["retrieved"] = True
				r.hset(key, mapping=data)
		else:
			data = {}

	if (len(data.keys()) == 0):
		return {
			"error": "Incorrect password",
			"message": "The password that was supplied does not match"
		}, 400
	data["dns"] = os.getenv("WG_DNS", "")
	data["id"] = key.split(":")[1]
	return data, 200
