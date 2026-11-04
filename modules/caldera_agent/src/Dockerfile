# docker build . -t ghcr.io/uadelaide/caldera-agent:latest
# docker push ghcr.io/uadelaide/caldera-agent:latest

FROM python:3.14

RUN apt-get update -y && apt-get install -y nmap
RUN pip install uv

WORKDIR /app

# Install dependencies seperately to utilise layer caching
COPY pyproject.toml .
COPY README.md .
COPY uv.lock .

RUN uv run sync

# Copy in Caldera agent source code
COPY src ./src

# Start the Caldera agent
CMD ["uv", "run", "python", "-m", "src.caldera_agent"]