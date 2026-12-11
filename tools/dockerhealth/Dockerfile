FROM golang:1.24-alpine AS build
WORKDIR /src
# Extra trust roots for TLS-inspecting networks (docker/ca/*.crt): added to the bundle, verification stays on.
COPY --from=ca / /tmp/extra-ca/
RUN for f in /tmp/extra-ca/*.crt /tmp/extra-ca/*.pem; do [ -f "$f" ] && { cat "$f"; echo; } >> /etc/ssl/certs/ca-certificates.crt; done; rm -rf /tmp/extra-ca; true
COPY go.mod main.go ./
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /dockerhealth .

FROM scratch
COPY --from=build /dockerhealth /dockerhealth
USER 65534:65534
EXPOSE 9101
ENTRYPOINT ["/dockerhealth"]
