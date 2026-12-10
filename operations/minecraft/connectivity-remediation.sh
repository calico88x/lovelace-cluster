#!/bin/sh
set -eu

CONFIG=/data/config/connectivity.json
MOD=/data/mods/connectivity-1.21.1-7.6.jar
BACKUP_DIR=/data/maintenance-backups/connectivity-20261210
BACKUP="$BACKUP_DIR/connectivity.json.original"
MODE="${1:-inspect}"

EXPECTED_CONFIG_SHA=6b95731807c56659d67f5c439439493834d0c42ad33baf23ef60d45bb7e73202
EXPECTED_MOD_SHA=2366973ddae5ba00b9ba15a26e5b610a6648038b9f2549bf81b9ae61342b281a

fail() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

checksum() {
    sha256sum "$1" | cut -d ' ' -f 1
}

validate_config() {
    jq -e '
        type == "object" and
        (.malformedtraffic | type == "object") and
        (.malformedtraffic.enabled | type == "boolean") and
        (.malformedtraffic.proxywhitelist | type == "array")
    ' "$1" >/dev/null
}

verify_backup() {
    test -f "$BACKUP" || fail "Backup not found"
    test "$(checksum "$BACKUP")" = "$EXPECTED_CONFIG_SHA" ||
        fail "Backup checksum mismatch"
    validate_config "$BACKUP"
}

case "$MODE" in
    inspect|apply|rollback) ;;
    *) fail "Usage: $0 inspect|apply|rollback" ;;
esac

test -f "$CONFIG" || fail "Configuration not found"
test ! -L "$CONFIG" || fail "Unexpected configuration symlink"
test -f "$MOD" || fail "Expected Connectivity version not found"

test "$(checksum "$MOD")" = "$EXPECTED_MOD_SHA" ||
    fail "Mod checksum mismatch"

validate_config "$CONFIG"

printf '=== Connectivity configuration ===\n'
sha256sum "$CONFIG" "$MOD"
stat -c 'Ownership=%u:%g Permissions=%a' "$CONFIG"
jq '.malformedtraffic' "$CONFIG"

if [ "$MODE" = inspect ]; then
    exit 0
fi

TEMP=$(mktemp "${CONFIG}.XXXXXX")
BACKUP_TEMP=
trap 'rm -f "$TEMP"; if [ -n "$BACKUP_TEMP" ]; then rm -f "$BACKUP_TEMP"; fi' EXIT
trap 'exit 1' HUP INT TERM

case "$MODE" in
    apply)
        if jq -e '.malformedtraffic.enabled == false' "$CONFIG" >/dev/null; then
            verify_backup

            test "$(jq -cS '.malformedtraffic.enabled = false' "$BACKUP")" = \
                 "$(jq -cS '.' "$CONFIG")" ||
                fail "Disabled configuration contains unrelated changes"

            printf 'Detector already disabled; no changes made.\n'
            exit 0
        fi

        test "$(checksum "$CONFIG")" = "$EXPECTED_CONFIG_SHA" ||
            fail "Configuration differs from audited baseline"

        mkdir -p "$BACKUP_DIR"

        if [ ! -e "$BACKUP" ]; then
            BACKUP_TEMP=$(mktemp "$BACKUP_DIR/.connectivity.XXXXXX")
            cp -p "$CONFIG" "$BACKUP_TEMP"

            test "$(checksum "$BACKUP_TEMP")" = "$EXPECTED_CONFIG_SHA" ||
                fail "Temporary backup checksum mismatch"

            mv -f "$BACKUP_TEMP" "$BACKUP"
            BACKUP_TEMP=
        fi

        verify_backup

        cp -p "$CONFIG" "$TEMP"

        jq '.malformedtraffic.enabled = false' \
            "$CONFIG" > "$TEMP"

        validate_config "$TEMP"

        jq -e '.malformedtraffic.enabled == false' \
            "$TEMP" >/dev/null

        test "$(jq -cS 'del(.malformedtraffic.enabled)' "$CONFIG")" = \
             "$(jq -cS 'del(.malformedtraffic.enabled)' "$TEMP")" ||
            fail "Unexpected configuration differences"

        test "$(checksum "$CONFIG")" = "$EXPECTED_CONFIG_SHA" ||
            fail "Configuration changed during operation"

        mv -f "$TEMP" "$CONFIG"
        ;;

    rollback)
        verify_backup

        if [ "$(checksum "$CONFIG")" = "$EXPECTED_CONFIG_SHA" ]; then
            printf 'Original configuration already restored.\n'
            exit 0
        fi

        test "$(jq -cS '.malformedtraffic.enabled = false' "$BACKUP")" = \
             "$(jq -cS '.' "$CONFIG")" ||
            fail "Configuration contains unrelated changes"

        cp -p "$BACKUP" "$TEMP"

        test "$(checksum "$TEMP")" = "$EXPECTED_CONFIG_SHA" ||
            fail "Rollback checksum mismatch"

        mv -f "$TEMP" "$CONFIG"
        ;;
esac

printf '\n=== Result ===\n'
sha256sum "$CONFIG"
stat -c 'Ownership=%u:%g Permissions=%a' "$CONFIG"
jq '.malformedtraffic' "$CONFIG"

printf '\nBackup: %s\n' "$BACKUP"
printf 'Operation completed: %s\n' "$MODE"
printf 'No server restart performed.\n'
