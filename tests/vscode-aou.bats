setup_file() {
    echo "# Running ${BATS_TEST_FILENAME##*/}" >&3
}

setup() {
    load common/common
}

readonly WORKBENCH_DIR="/app/code-server/lib/vscode/out/vs/code/browser/workbench"

@test "large-file download patch is applied to workbench.js" {
    exec_in_container root grep -q 'file too large' "${WORKBENCH_DIR}/workbench.js"
}

@test "workbench.html loads the policy scripts and patched bundle with cache-busting hashes" {
    exec_in_container root grep -q 'aou-policy-interceptor.js?v=[0-9a-f]\{12\}' "${WORKBENCH_DIR}/workbench.html"
    exec_in_container root grep -q 'aou-policy-styles.css?v=[0-9a-f]\{12\}' "${WORKBENCH_DIR}/workbench.html"
    exec_in_container root grep -q 'workbench.js?v=[0-9a-f]\{12\}' "${WORKBENCH_DIR}/workbench.html"
}

@test "user has no sudo access" {
    ! exec_in_container root test -e /etc/sudoers.d/abc
}

@test "AoU environment variables reach the code-server process" {
    exec_in_container root bash -c 'echo "export AOU_TEST_VAR=hello" > /config/.aou-env && chown abc:abc /config/.aou-env'
    exec_in_container root /workspace/setup-vscode-env.sh abc /config
    # The service restarts; wait for it to come back with the variable set.
    for _ in $(seq 30); do
        if exec_in_container abc bash -c 'tr "\0" "\n" < /proc/$(pgrep -of "lib/node .*code-server")/environ | grep -qx AOU_TEST_VAR=hello'; then
            exec_in_container root rm -f /config/.aou-env
            return 0
        fi
        sleep 2
    done
    exec_in_container root rm -f /config/.aou-env
    return 1
}
