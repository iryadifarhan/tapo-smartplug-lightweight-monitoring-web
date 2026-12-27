# syntax=docker/dockerfile:1
FROM --platform=$BUILDPLATFORM golang:1.27.1-bookworm@sha256:8d48e12ec56735e9358640898b9d9b9fcca110612ed8a5567438c0a1baa24e66 AS build
ARG TARGETOS
ARG TARGETARCH
WORKDIR /build
COPY go.mod go.sum ./
RUN go mod download
COPY *_go.go ./
COPY internal ./internal
COPY src/static ./src/static
COPY tests/fixtures/go-migration/openapi.json ./tests/fixtures/go-migration/openapi.json
RUN CGO_ENABLED=0 GOOS=$TARGETOS GOARCH=$TARGETARCH \
    go build -mod=readonly -buildvcs=false -trimpath -ldflags="-s -w" -o /out/smart-plug-monitor . \
    && install -d -m 0750 -o 10001 -g 10001 /out/data /out/logs

FROM scratch
WORKDIR /app
COPY --from=build /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
COPY --from=build /out/smart-plug-monitor /app/smart-plug-monitor
COPY --from=build --chown=10001:10001 /out/data /app/data
COPY --from=build --chown=10001:10001 /out/logs /app/logs
COPY config/settings.yaml /app/config/settings.yaml
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["/app/smart-plug-monitor", "healthcheck"]
ENTRYPOINT ["/app/smart-plug-monitor"]
