FROM rust:1.100.1-slim AS build
WORKDIR /src
COPY backend/ backend/
WORKDIR /src/backend
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/src/backend/target,id=obstack-gateway-release \
    cargo build --locked --release -j 3 -p eagle-ingest-gateway -p eagle-status \
    && mkdir /programs && cp target/release/eagle-ingest-gateway target/release/eagle-status /programs/
FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates && rm -rf /var/lib/apt/lists/*
COPY --from=build /programs/ /usr/bin/
ENTRYPOINT ["/usr/bin/eagle-ingest-gateway"]
