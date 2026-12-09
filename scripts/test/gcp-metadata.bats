#!/usr/bin/env bats

setup() {
    source "${BATS_TEST_DIRNAME}/../../startupscript/butane/gcp/metadata-utils.sh"
    # Simulate curl's body plus HTTP status without cloud access.
    # Invoked indirectly by the sourced production helper.
    # shellcheck disable=SC2317
    curl() { printf '%s\n%s' "${BODY}" "${CODE}"; return "${CURL_STATUS:-0}"; }
}

@test "checked metadata returns scope on 200 and default only on 404" {
    CODE=200 BODY=READER
    [ "$(get_metadata_value_checked wb-shared-app-access-scope '')" = READER ]
    CODE=404 BODY='not found'
    [ -z "$(get_metadata_value_checked wb-shared-app-access-scope '')" ]
}

@test "checked metadata rejects service and transport failures" {
    CODE=503 BODY='unavailable'
    run get_metadata_value_checked wb-shared-app-access-scope ''
    [ "${status}" -ne 0 ]
    CODE=000 CURL_STATUS=7
    run get_metadata_value_checked wb-shared-app-access-scope ''
    [ "${status}" -ne 0 ]
}
