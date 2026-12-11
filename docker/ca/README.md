# Extra CA certificates for image builds

If your network inspects TLS (a corporate proxy, a filtering gateway, a PyPI/Docker mirror with a private CA), the host
trusts the proxy's root certificate but the containers used during `docker build` do not, so downloads fail with
`CERTIFICATE_VERIFY_FAILED ... self-signed certificate in certificate chain`.

Put the root certificate(s) here as PEM files named `*.crt` (or `*.pem`). Every Dockerfile of this project appends them
to the image's CA bundle for the build (and only adds trust; it never turns verification off).

Easiest way: `docker/net-doctor.sh --fix` finds the certificate the host already trusts and copies it here for you.

Public certificates only. Never put a private key in this directory.
