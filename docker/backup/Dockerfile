FROM alpine:3.20
COPY --from=ca / /tmp/extra-ca/
RUN for f in /tmp/extra-ca/*.crt /tmp/extra-ca/*.pem; do [ -f "$f" ] && { cat "$f"; echo; } >> /etc/ssl/certs/ca-certificates.crt; done; rm -rf /tmp/extra-ca; true
RUN apk add --no-cache postgresql15-client redis tzdata openssl tar gzip
COPY backup.sh pitr.sh /usr/local/bin/
RUN chmod 755 /usr/local/bin/backup.sh /usr/local/bin/pitr.sh && adduser -D -u 10001 backup
USER 10001
ENTRYPOINT ["/usr/local/bin/backup.sh"]
