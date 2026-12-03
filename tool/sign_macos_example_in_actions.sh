#!/usr/bin/env bash
set -euo pipefail

[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_OS:-} == macOS ]] || {
  echo 'Run this helper on the hosted macOS job.' >&2
  exit 2
}
[[ ${ASC_TEAM_KEY_ID:-} =~ ^[[:alnum:]]{10}$ &&
   ${ASC_TEAM_ISSUER_ID:-} =~ ^[[:xdigit:]]{8}(-[[:xdigit:]]{4}){3}-[[:xdigit:]]{12}$ ]] || {
  echo 'The App Store Connect team Key ID or Issuer ID is missing or malformed.' >&2
  exit 2
}

umask 077
work=$(mktemp -d "${RUNNER_TEMP:?}/macos-vpn-signing.XXXXXXXX")
output="${GITHUB_WORKSPACE:?}/build/macos-live-vpn-preflight"
mkdir -p "$output"
key="$work/AuthKey_${ASC_TEAM_KEY_ID}.p8"
keychain="$work/development.keychain-db"
log="$work/xcode.log"
original_default=$(security default-keychain -d user | tr -d '"' | sed 's/^ *//')
original_search=()
while IFS= read -r path; do
  [[ -n "$path" ]] && original_search+=("$path")
done < <(security list-keychains -d user | tr -d '"' | sed 's/^ *//')
cleanup() {
  if [[ -n "$original_default" ]]; then security default-keychain -d user -s "$original_default" || true; fi
  if (( ${#original_search[@]} )); then security list-keychains -d user -s "${original_search[@]}" || true; fi
  if [[ -f "$keychain" ]]; then security delete-keychain "$keychain" || true; fi
  rm -f -- "$key" "$log"
  rmdir "$work"
}
trap cleanup EXIT

if ! printf '%s' "${ASC_TEAM_KEY_BASE64:?}" | base64 -D > "$key" 2>/dev/null ||
   ! openssl pkey -in "$key" -noout >/dev/null 2>&1; then
  echo 'The Team API key must be the base64-encoded App Store Connect .p8 file.' >&2
  exit 2
fi
unset ASC_TEAM_KEY_BASE64
password=$(openssl rand -hex 32)
security create-keychain -p "$password" "$keychain"
security set-keychain-settings -lut 1800 "$keychain"
security unlock-keychain -p "$password" "$keychain"
security list-keychains -d user -s "$keychain" ${original_search[@]+"${original_search[@]}"}
security default-keychain -d user -s "$keychain"
unset password

provisioning=(
  -allowProvisioningUpdates
  -authenticationKeyPath "$key"
  -authenticationKeyID "$ASC_TEAM_KEY_ID"
  -authenticationKeyIssuerID "$ASC_TEAM_ISSUER_ID"
)
if [[ ${REGISTER_RUNNER:-false} == true ]]; then
  provisioning+=(-allowProvisioningDeviceRegistration)
fi
cd "$GITHUB_WORKSPACE/example"
if ! xcodebuild -workspace macos/Runner.xcworkspace -scheme Runner -configuration Release \
  -destination 'platform=macOS' "${provisioning[@]}" ARCHS="$(uname -m)" ONLY_ACTIVE_ARCH=YES \
  CODE_SIGN_STYLE=Automatic CODE_SIGNING_ALLOWED=YES CODE_SIGNING_REQUIRED=YES ENABLE_DEBUG_DYLIB=NO \
  CONFIGURATION_BUILD_DIR="$output/app" build > "$log" 2>&1; then
  if grep -Eiq 'authenticate|authentication|HTTP 401|HTTP 403|not authorized|contract|agreement' "$log"; then
    result='Apple did not authorize provisioning. Check the Team API key access and membership.'
  elif grep -Eiq 'register.*device|device.*not.*(registered|included)|no devices|could not be registered' "$log"; then
    result='Apple could not provision this Mac. Check device registration and the team signing policy.'
  elif grep -Eiq 'no profiles|provisioning profile|signing certificate' "$log"; then
    result='Xcode could not obtain the Apple Development certificate or provisioning profiles for Example.'
  else
    result='The Example build failed before the installed VPN check.'
  fi
  printf '%s\n' "$result" | tee "$output/provisioning-result.txt" >&2
  exit 1
fi

app="$output/app/flutter_vless_example.app"
codesign --verify --deep --strict "$app"
for bundle in "$app" "$app/Contents/PlugIns/XrayTunnel.appex" "$app/Contents/PlugIns/VlessControls.appex"; do
  [[ -f "$bundle/Contents/embedded.provisionprofile" ]]
  signature=$(codesign --display --verbose=2 "$bundle" 2>&1)
  grep -q '^Authority=Apple Development:' <<< "$signature"
done
printf '%s\n' 'Apple Development signatures and embedded profiles verified for Example and both extensions.' \
  | tee "$output/provisioning-result.txt"
