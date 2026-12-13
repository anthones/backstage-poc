# Source after your edited POC profile. Forward only non-secret POC configuration.
poc_sudo() {
  local -a environment=()
  local item
  while IFS= read -r -d '' item; do
    if [[ "$item" == POC_*=* ]]; then environment+=("$item"); fi
  done < <(env -0)
  sudo env "${environment[@]}" "$@"
}
poc_identity() { poc_sudo "$POC_IDENTITY_COMPOSE" "$@"; }
poc_backstage() { poc_sudo "$POC_BACKSTAGE_COMPOSE" "$@"; }
poc_kiwi() { poc_sudo "$POC_KIWI_COMPOSE" "$@"; }
poc_https_pin() (
  set -o pipefail
  local key
  key=$(poc_sudo openssl x509 -in "$POC_HTTPS_PIN_CERT" -pubkey -noout |
    openssl pkey -pubin -outform DER | openssl dgst -sha256 -binary | openssl base64 -A) || return
  [[ -n "$key" ]] || return 1
  printf 'sha256//%s\n' "$key"
)
poc_https() {
  # Prefer a verified CA when available. Failure must not fall back to pin mode.
  if [[ -n "${POC_HTTPS_CA_CERT:-}" ]]; then
    poc_sudo curl -q --noproxy '*' --cacert "$POC_HTTPS_CA_CERT" \
      --fail --silent --show-error "$@"
    return $?
  fi
  local pin
  pin=$(poc_https_pin) || return
  [[ -n "$pin" ]] || return 1
  curl -q --noproxy '*' --insecure --pinnedpubkey "$pin" --fail --silent --show-error "$@"
}
