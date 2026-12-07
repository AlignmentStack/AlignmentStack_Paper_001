FROM python:3.14-slim

# git is needed so every evaluation can record the exact commit it ran from.
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system --add safe.directory /repo

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

# The source is not copied in: docker-compose mounts the whole repository at /repo
# (read-only), so the code that runs is exactly the code in git, and the recorded
# commit is correct.
WORKDIR /repo/backend
