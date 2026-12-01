# Multi-stage build for MinIO from official open-source repository
FROM golang:1.24-alpine AS builder

ARG MINIO_VERSION=RELEASE.2025-10-15T17-29-55Z

RUN apk add --no-cache git ca-certificates make bash

WORKDIR /go/src/github.com/minio/minio

RUN git clone --depth 1 --branch ${MINIO_VERSION} https://github.com/minio/minio.git . && \
    CGO_ENABLED=0 go build -tags kqueue -trimpath --ldflags "-s -w" -o /go/bin/minio .

FROM alpine:3.21

# Install curl for docker healthcheck
RUN apk add --no-cache ca-certificates curl && \
    addgroup -S minio && adduser -S minio -G minio && \
    mkdir -p /data && chown -R minio:minio /data

COPY --from=builder /go/bin/minio /usr/bin/minio

USER minio
VOLUME ["/data"]

EXPOSE 9000 9001

ENTRYPOINT ["/usr/bin/minio"]
CMD ["server", "/data", "--console-address", ":9001"]
