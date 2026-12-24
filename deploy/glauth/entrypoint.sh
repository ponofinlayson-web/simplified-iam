#!/bin/sh
# Entrypoint for the glauth demo directory container.
#
# The glauth image is distroless (no cat/ls/nc/openssl), so the certificate pair it serves is
# generated once on the host by deploy/glauth/generate-demo-cert.sh and committed (demo
# credential only). The directory is mounted read-only and glauth is exec'd directly.
#
# glauth only supports LDAPS (no StartTLS), so the demo proves the LDAPS + private-CA path;
# StartTLS is covered by the mocked connector tests.
set -eu

exec /app/glauth --config /etc/glauth/config.cfg
