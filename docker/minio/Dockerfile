# MinIO built from the official open-source repository.
# MinIO stopped publishing community Docker images in October 2025, so we build the
# pinned release ourselves instead of relying on unofficial third-party images.

FROM golang:1.27.4-alpine3.24 AS builder

ARG MINIO_VERSION=RELEASE.2025-10-15T17-29-55Z

RUN apk add --no-cache git ca-certificates

WORKDIR /src

# Stamp the release into the binary the same way MinIO's own build script does, so
# `minio --version` reports the real release instead of DEVELOPMENT.GOGET.
RUN git clone --depth 1 --branch "${MINIO_VERSION}" https://github.com/minio/minio.git . && \
    release_time="$(echo "${MINIO_VERSION#RELEASE.}" | sed -E 's/T([0-9]{2})-([0-9]{2})-([0-9]{2})Z/T\1:\2:\3Z/')" && \
    commit="$(git rev-parse HEAD)" && \
    pkg=github.com/minio/minio/cmd && \
    CGO_ENABLED=0 go build -tags kqueue -trimpath -o /out/minio \
      -ldflags "-s -w -X ${pkg}.Version=${release_time} -X ${pkg}.ReleaseTag=${MINIO_VERSION} \
                -X ${pkg}.CommitID=${commit} -X ${pkg}.ShortCommitID=$(echo "${commit}" | cut -c1-12)" .

FROM alpine:3.24.4

# curl is used by the compose healthcheck.
RUN apk add --no-cache ca-certificates curl && \
    addgroup -S minio && adduser -S minio -G minio && \
    mkdir -p /data && chown minio:minio /data

COPY --from=builder /out/minio /usr/bin/minio

USER minio
VOLUME ["/data"]

EXPOSE 9000 9001

ENTRYPOINT ["/usr/bin/minio"]
CMD ["server", "/data", "--console-address", ":9001"]
