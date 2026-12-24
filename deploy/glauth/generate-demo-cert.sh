#!/bin/sh
# Regenerates the self-signed demo certificate pair used by the glauth LDAPS listener.
#
# The generated pair is committed to the repo on purpose: it is a *demo* credential for
# the `directory` compose profile only (never use in production). Shipping it lets the
# app and the smoke test validate the demo directory with tls_verify=true, which proves
# the private-CA path works end to end.
#
# Usage (from the repo root):  ./deploy/glauth/generate-demo-cert.sh
set -eu

cd "$(dirname "$0")"

openssl req -x509 -newkey rsa:2048 -sha256 -days 3650 -nodes \
  -keyout demo-directory-key.pem \
  -out demo-directory-cert.pem \
  -subj "/CN=directory" \
  -addext "subjectAltName=DNS:directory,DNS:localhost,IP:127.0.0.1"

# The public certificate is what the app trusts as its CA bundle; glauth wants the
# certificate and the private key concatenated for its LDAPS listener.
cp demo-directory-cert.pem directory-ca.pem
cat demo-directory-cert.pem demo-directory-key.pem > demo-directory-combined.pem

echo "wrote deploy/glauth/directory-ca.pem + demo-directory-combined.pem"
