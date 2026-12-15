#!/usr/bin/env bats

setup() {
    source "${BATS_TEST_DIRNAME}/../../startupscript/butane/container-utils.sh"
    # Invoked indirectly by the sourced production helper.
    # shellcheck disable=SC2317
    docker() { printf '%s\n' "${INSPECT}"; }
}

@test "proxy target uses the container address and port, not the published host port" {
    INSPECT='[{"NetworkSettings":{"Ports":{"8080/tcp":[{"HostIp":"0.0.0.0","HostPort":"49152"}]},"Networks":{"app-network":{"IPAddress":"172.18.0.2"}}}}]'
    [ "$(proxy_target_address application-server)" = '172.18.0.2:8080' ]
}

@test "proxy target skips unpublished, loopback-only and UDP ports" {
    INSPECT='[{"NetworkSettings":{"Ports":{"53/udp":[{"HostIp":"0.0.0.0","HostPort":"53"}],"7860/tcp":null,"8000/tcp":[{"HostIp":"127.0.0.1","HostPort":"8000"}],"8080/tcp":[{"HostIp":"::","HostPort":"49152"}]},"Networks":{"app-network":{"IPAddress":"172.18.0.2"}}}}]'
    [ "$(proxy_target_address application-server)" = '172.18.0.2:8080' ]
}

@test "proxy target takes the first of several published ports" {
    INSPECT='[{"NetworkSettings":{"Ports":{"7860/tcp":[{"HostIp":"0.0.0.0","HostPort":"49153"}],"8080/tcp":[{"HostIp":"0.0.0.0","HostPort":"49152"}]},"Networks":{"app-network":{"IPAddress":"172.18.0.2"}}}}]'
    [ "$(proxy_target_address application-server)" = '172.18.0.2:7860' ]
}

@test "proxy target uses app-network only, whatever else is attached" {
    INSPECT='[{"NetworkSettings":{"Ports":{"8080/tcp":[{"HostIp":"0.0.0.0","HostPort":"49152"}]},"Networks":{"a-first":{"IPAddress":"172.19.0.2"},"app-network":{"IPAddress":"172.18.0.2"}}}}]'
    [ "$(proxy_target_address application-server)" = '172.18.0.2:8080' ]
    INSPECT='[{"NetworkSettings":{"Ports":{"8080/tcp":[{"HostIp":"0.0.0.0","HostPort":"49152"}]},"Networks":{"a-first":{"IPAddress":"172.19.0.2"}}}}]'
    run proxy_target_address application-server
    [ "${status}" -ne 0 ]
    [[ "${output}" == *'no app-network address'* ]]
}

@test "proxy target refuses a missing published port or inspect failure" {
    INSPECT='[{"NetworkSettings":{"Ports":{"8080/tcp":null},"Networks":{"app-network":{"IPAddress":"172.18.0.2"}}}}]'
    run proxy_target_address application-server
    [ "${status}" -ne 0 ]
    [[ "${output}" == *'no published TCP port'* ]]
    docker() { return 1; }
    run proxy_target_address application-server
    [ "${status}" -ne 0 ]
}
