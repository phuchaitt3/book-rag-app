# The app's API image plus the Redis queue library: an experiment, never shipped (#419).
# The image must be built from commit fe797c0 or older: later ones have no Procrastinate (#502).
ARG API_IMAGE
FROM ghcr.io/astral-sh/uv:0.13.6 AS uv
FROM ${API_IMAGE}
COPY --from=uv /uv /tmp/uv
RUN /tmp/uv pip install --python /app/.venv/bin/python --no-cache \
    taskiq==0.13.0 taskiq-redis==1.2.4 numpy
WORKDIR /exp
COPY *.py ./
CMD ["sleep", "infinity"]
