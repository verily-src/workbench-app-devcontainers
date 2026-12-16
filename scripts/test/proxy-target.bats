#!/usr/bin/env bats

setup() {
    source "${BATS_TEST_DIRNAME}/../../startupscript/butane/container-utils.sh"
    # Invoked indirectly by the sourced production helper.
    # shellcheck disable=SC2317
    docker() { printf '%s\n' "${INSPECT}"; }
}

@test "proxy target uses the container name and port, not the published host port" {
    INSPECT='[{"Name":"/application-server","NetworkSettings":{"Ports":{"8080/tcp":[{"HostIp":"0.0.0.0","HostPort":"49152"}]},"Networks":{"app-network":{"IPAddress":"172.18.0.2"}}}}]'
    [ "$(proxy_target_address application-server)" = 'application-server:8080' ]
}

@test "proxy target names the inspected container, including when selected by ID" {
    INSPECT='[{"Name":"/browser","NetworkSettings":{"Ports":{"3000/tcp":[{"HostIp":"0.0.0.0","HostPort":"3000"}],"3001/tcp":null},"Networks":{"app-network":{"IPAddress":""},"backend-network":{"IPAddress":""}}}}]'
    [ "$(proxy_target_address 0123abcd)" = 'browser:3000' ]
}

@test "proxy target skips unpublished, loopback-only and UDP ports" {
    INSPECT='[{"Name":"/application-server","NetworkSettings":{"Ports":{"53/udp":[{"HostIp":"0.0.0.0","HostPort":"53"}],"7860/tcp":null,"8000/tcp":[{"HostIp":"127.0.0.1","HostPort":"8000"}],"8080/tcp":[{"HostIp":"::","HostPort":"49152"}]},"Networks":{"app-network":{"IPAddress":"172.18.0.2"}}}}]'
    [ "$(proxy_target_address application-server)" = 'application-server:8080' ]
}

@test "proxy target takes the first of several published ports" {
    INSPECT='[{"Name":"/application-server","NetworkSettings":{"Ports":{"7860/tcp":[{"HostIp":"0.0.0.0","HostPort":"49153"}],"8080/tcp":[{"HostIp":"0.0.0.0","HostPort":"49152"}]},"Networks":{"app-network":{"IPAddress":"172.18.0.2"}}}}]'
    [ "$(proxy_target_address application-server)" = 'application-server:7860' ]
}

@test "proxy target refuses a container that is not on app-network" {
    INSPECT='[{"Name":"/application-server","NetworkSettings":{"Ports":{"8080/tcp":[{"HostIp":"0.0.0.0","HostPort":"49152"}]},"Networks":{"other":{"IPAddress":"172.19.0.2"}}}}]'
    run proxy_target_address application-server
    [ "${status}" -ne 0 ]
    [[ "${output}" == *'not on app-network'* ]]
}

@test "proxy target refuses a missing published port or inspect failure" {
    INSPECT='[{"Name":"/application-server","NetworkSettings":{"Ports":{"8080/tcp":null},"Networks":{"app-network":{"IPAddress":"172.18.0.2"}}}}]'
    run proxy_target_address application-server
    [ "${status}" -ne 0 ]
    [[ "${output}" == *'no published TCP port'* ]]
    docker() { return 1; }
    run proxy_target_address application-server
    [ "${status}" -ne 0 ]
}
