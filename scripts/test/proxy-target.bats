#!/usr/bin/env bats

setup() {
    source "${BATS_TEST_DIRNAME}/../../startupscript/butane/container-utils.sh"
    # Invoked indirectly by the sourced production helper.
    # shellcheck disable=SC2317
    docker() { printf '%s\n' "${INSPECT}"; }
}

@test "proxy target uses the container port rather than the published host port" {
    INSPECT='[{"NetworkSettings":{"Ports":{"8080/tcp":[{"HostIp":"0.0.0.0","HostPort":"49152"}]},"Networks":{"app-network":{"IPAddress":"172.18.0.2"}}}}]'
    [ "$(proxy_target_address application-server READER)" = '172.18.0.2:8080' ]
}

@test "proxy target supports IPv6 and ignores unpublished dashboard ports" {
    INSPECT='[{"NetworkSettings":{"Ports":{"7860/tcp":null,"8080/tcp":[{"HostIp":"::","HostPort":"49152"}]},"Networks":{"app-network":{"IPAddress":"","GlobalIPv6Address":"fd00::2"}}}}]'
    [ "$(proxy_target_address application-server READER)" = '[fd00::2]:8080' ]
}

@test "proxy target refuses a missing address or missing published main port" {
    INSPECT='[{"NetworkSettings":{"Ports":{"8080/tcp":[{"HostIp":"0.0.0.0","HostPort":"49152"}]},"Networks":{}}}]'
    run proxy_target_address application-server READER
    [ "${status}" -ne 0 ]
    INSPECT='[{"NetworkSettings":{"Ports":{"8080/tcp":null},"Networks":{"app-network":{"IPAddress":"172.18.0.2"}}}}]'
    run proxy_target_address application-server READER
    [ "${status}" -ne 0 ]
}

@test "proxy target propagates Docker inspection failure" {
    docker() { return 1; }
    run proxy_target_address application-server READER
    [ "${status}" -ne 0 ]
}

@test "private apps retain the published host port without a container address" {
    INSPECT='[{"NetworkSettings":{"Ports":{"8080/tcp":[{"HostIp":"0.0.0.0","HostPort":"49152"}]},"Networks":{}}}]'
    [ "$(proxy_target_address application-server '' localhost)" = 'localhost:49152' ]
    [ "$(proxy_target_address application-server '' custom-host)" = 'custom-host:49152' ]
}

@test "shared apps reject multiple published ports rather than guessing the main port" {
    INSPECT='[{"NetworkSettings":{"Ports":{"7860/tcp":[{"HostIp":"0.0.0.0","HostPort":"49153"}],"8080/tcp":[{"HostIp":"0.0.0.0","HostPort":"49152"}]},"Networks":{"app-network":{"IPAddress":"172.18.0.2"}}}}]'
    run proxy_target_address application-server READER
    [ "${status}" -ne 0 ]
    [[ "${output}" == *'exactly one published TCP main port'* ]]
}

@test "shared apps select app-network even when another network comes first" {
    INSPECT='[{"NetworkSettings":{"Ports":{"8080/tcp":[{"HostIp":"0.0.0.0","HostPort":"49152"}]},"Networks":{"other":{"IPAddress":"172.19.0.2"},"app-network":{"IPAddress":"172.18.0.2"}}}}]'
    [ "$(proxy_target_address application-server READER)" = '172.18.0.2:8080' ]
    [ "$(proxy_target_address application-server WRITER)" = '172.18.0.2:8080' ]
    INSPECT='[{"NetworkSettings":{"Ports":{"8080/tcp":[{"HostIp":"0.0.0.0","HostPort":"49152"}]},"Networks":{"other":{"IPAddress":"172.19.0.2"}}}}]'
    run proxy_target_address application-server READER
    [ "${status}" -ne 0 ]
}

@test "invalid sharing scope does not fall back to private routing" {
    INSPECT='[]'
    run proxy_target_address application-server invalid
    [ "${status}" -ne 0 ]
    [[ "${output}" == *'invalid shared-app access scope'* ]]
}
