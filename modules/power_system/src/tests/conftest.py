from __future__ import annotations

from collections.abc import Generator

import pytest
from flask import Flask
from flask.testing import FlaskClient

from src.main import create_app


@pytest.fixture()
def app() -> Generator[Flask, None, None]:
    flask_app = create_app(
        {
            "TESTING": True,
            "required_load_kw": 100.0,
            "input_timeout_s": 5.0,
            "cycle_interval_s": 1.0,
            "auto_tick_enabled": False,
            "history_storage_path": None,
        }
    )
    yield flask_app
    feeder = flask_app.extensions.get("power_feeder")
    if feeder is not None:
        feeder.stop()


@pytest.fixture()
def client(app: Flask) -> Generator[FlaskClient, None, None]:
    with app.test_client() as flask_client:
        yield flask_client
