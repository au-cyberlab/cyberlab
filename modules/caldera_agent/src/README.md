# Caldera Agent

## .env File Contents

You will need to create a .env file with the following contents.

```bash
PUID=1000
PGID=1000
TZ=Australia/Adelaide
LOG_LEVEL=INFO # INFO, DEBUG, ERROR, WARN
RL_AGENT_URL="http://localhost:9001/api/attacker"
CALDERA_SERVER="http://localhost:8888/weather"
```

## Run Caldera Agent

```bash
python -m src.caldera_agent
```
