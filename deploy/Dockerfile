FROM python:3.11-slim

WORKDIR /app
COPY config/ ./config/
COPY orchestrator/ ./orchestrator/
COPY run.py ./

ENV PYTHONUNBUFFERED=1
CMD ["python3", "run.py"]
