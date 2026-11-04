"""WSGI entry point for gunicorn: ``gunicorn app.wsgi:application``."""

from app.app import create_app

application = create_app()
