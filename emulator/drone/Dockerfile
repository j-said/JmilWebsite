FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY drone_emulator/ drone_emulator/

RUN useradd --uid 10001 --no-create-home emulator
USER emulator

ENTRYPOINT ["python", "-m", "drone_emulator"]
