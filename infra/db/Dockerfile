# Postgres 17 with pgvector and pg_textsearch, the keyword search's index (ADR 0012, #461).
#
# The base is pinned to Debian 12 (bookworm), the release existing databases were created on: the
# moving `pg17` tag is now Debian 13, whose collation rules can differ and would make existing text
# indexes unreliable. pg_textsearch comes from the PostgreSQL project's own apt repository, which the
# base image already trusts. That repository keeps only recent versions; older ones stay at
# https://apt-archive.postgresql.org.
FROM pgvector/pgvector:0.8.7-pg17-bookworm@sha256:b513c48566e4777cd3370451400000c78eda6a08131d68f4c31d4a76f27bd8fd

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        postgresql-17-pg-textsearch=1.6.1+dfsg-1.pgdg12+1 \
    && rm -rf /var/lib/apt/lists/*

# In CMD, not in postgresql.conf: an existing data folder keeps its own configuration file.
CMD ["postgres", "-c", "shared_preload_libraries=pg_textsearch"]
