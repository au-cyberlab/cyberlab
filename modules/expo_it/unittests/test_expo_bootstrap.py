import importlib.util
import sqlite3
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "modules/expo_it/playbooks/files/bootstrap_example_users.py"
VALUES = ROOT / "modules/expo_it/values.yml"


def load_bootstrap():
    spec = importlib.util.spec_from_file_location("expo_bootstrap_example_users", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Accounts:
    @staticmethod
    def create_account(connection, *, email, team, status, password_hash, teams):
        assert team in teams
        connection.execute(
            "INSERT INTO accounts(email,team,access_status,password_hash) VALUES(?,?,?,?)",
            (email, team, status, password_hash),
        )


class PasswordHash:
    @staticmethod
    def hash(password):
        return f"hashed:{password}"


def test_example_bootstrap_creates_three_local_users_once():
    bootstrap = load_bootstrap()
    exercise = yaml.safe_load(VALUES.read_text())["exercise_defaults"]
    teams = [team["id"] for team in exercise["expo_teams"]]
    declared = exercise["expo_example_users"]
    users = bootstrap.prepare_users(declared, teams, "admin@example.com")
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute(
        "CREATE TABLE accounts(email TEXT UNIQUE, team TEXT, access_status TEXT, "
        "password_hash TEXT, is_admin INTEGER DEFAULT 0)"
    )
    with connection:
        assert bootstrap.create_missing_users(connection, users, Accounts, PasswordHash, teams) == 3
    with connection:
        assert bootstrap.create_missing_users(connection, users, Accounts, PasswordHash, teams) == 0
    rows = connection.execute("SELECT email,team,access_status,password_hash FROM accounts ORDER BY team").fetchall()
    assert [(row["team"], row["access_status"]) for row in rows] == [
        ("bt01", "active"), ("bt02", "active"), ("bt03", "active")
    ]
    assert all(row["password_hash"].startswith("hashed:") for row in rows)


def test_example_bootstrap_rejects_admin_and_invalid_users():
    bootstrap = load_bootstrap()
    with pytest.raises(ValueError, match="Invalid example user"):
        bootstrap.prepare_users(
            [{"email": "admin@example.com", "team": "bt01", "password": "example-password-bt01"}],
            ["bt01"],
            "admin@example.com",
        )
    with pytest.raises(ValueError, match="Invalid example user"):
        bootstrap.prepare_users(
            [{"email": "bad address", "team": "bt01", "password": "example-password-bt01"}],
            ["bt01"],
            "admin@example.com",
        )
