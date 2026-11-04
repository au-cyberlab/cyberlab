"""Create EXPO-IT's configured local example accounts without changing existing ones."""

import json
import re
import sys
from contextlib import closing


def validate_user(raw_user, teams, admin_email, seen):
    if not isinstance(raw_user, dict):
        raise ValueError("Expected an example user object")

    email = raw_user.get("email", "")
    team = raw_user.get("team", "")
    password = raw_user.get("password", "")
    if not isinstance(email, str) or not isinstance(team, str):
        raise ValueError("Invalid example user email or team")

    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+", email):
        raise ValueError("Invalid example user email or team")
    if email == admin_email or email in seen or team not in teams:
        raise ValueError("Invalid example user email or team")
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        raise ValueError("Example user password must contain 12 to 128 characters")
    return email, team, password


def prepare_users(raw_users, teams, admin_email):
    if not isinstance(raw_users, list):
        raise ValueError("Expected a list of example users")

    seen = set()
    users = []
    for raw_user in raw_users:
        user = validate_user(raw_user, teams, admin_email, seen)
        seen.add(user[0])
        users.append(user)
    return users


def create_missing_users(connection, users, accounts, password_hash, teams):
    created = 0
    connection.execute("BEGIN IMMEDIATE")
    for email, team, password in users:
        existing = connection.execute("SELECT is_admin FROM accounts WHERE email=?", (email,)).fetchone()
        if existing is not None:
            if existing["is_admin"]:
                raise ValueError("An example user email belongs to an administrator")
            continue
        accounts.create_account(
            connection,
            email=email,
            team=team,
            status="active",
            password_hash=password_hash.hash(password),
            teams=teams,
        )
        created += 1
    return created


def main():
    sys.path.insert(0, "/app")
    from app import accounts
    from app.main import app, connect_database

    if app.state.oauth["enabled"]:
        raise ValueError("Local example users require local sign-in")
    users = prepare_users(json.load(sys.stdin), app.state.teams, app.state.admin["email"])
    with closing(connect_database(app)) as connection, connection:
        created = create_missing_users(connection, users, accounts, app.state.password_hash, app.state.teams)
    print(f"Created {created} example users")


if __name__ == "__main__":
    main()
