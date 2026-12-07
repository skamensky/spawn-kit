{ ... }:
let
  variables = {
    SSL_CERT_FILE = "/etc/ssl/certs/ca-certificates.crt";
    REQUESTS_CA_BUNDLE = "/etc/ssl/certs/ca-certificates.crt";
    CURL_CA_BUNDLE = "/etc/ssl/certs/ca-certificates.crt";
    NIX_SSL_CERT_FILE = "/etc/ssl/certs/ca-certificates.crt";
    DENO_TLS_CA_STORE = "system";
    # Node's system store (OpenSSL's default paths on Linux). Claude Code sets the
    # same variable for its shells; the older --use-openssl-ca in NODE_OPTIONS
    # makes Node refuse to start next to it.
    NODE_USE_SYSTEM_CA = "1";
  };
in
{
  # Host trust belongs to Ubuntu/Ansible or NixOS. User clients should consume
  # that maintained bundle rather than stale language-runtime snapshots.
  home.sessionVariables = variables;
  # home.sessionVariables only reaches login shells. GDM starts Plasma without one, so
  # programs opened from the desktop and user services had none of these and fell back
  # to their runtime's own snapshot. environment.d gives the user manager the same values.
  systemd.user.sessionVariables = variables;
}
