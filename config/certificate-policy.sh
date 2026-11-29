# Security policy: use the maintained system CA bundle instead of stale runtime
# roots. Never turn certificate verification off.
export SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
export REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
export CURL_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
export NIX_SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
export DENO_TLS_CA_STORE=system
export NODE_USE_SYSTEM_CA=1
