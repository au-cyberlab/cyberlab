# NOTE: This image must be built from the root of the CyberLab project.
# docker build -f containers/power_system/Dockerfile -t ghcr.io/uadelaide/power-system:latest .

FROM python:3.11-slim

WORKDIR /app/containers/power_system

RUN pip install uv

COPY ./power_system/src/pyproject.toml ./
COPY ./power_system/src/README.md ./
COPY ./power_system/src/src ./src
COPY ./power_system/src/config.yaml ./
RUN uv sync --no-dev

EXPOSE 9003
CMD ["uv", "run", "gunicorn", "-w", "1", "--threads", "4", "--timeout", "120", "--bind", "0.0.0.0:9003", "src.wsgi:APP"]
