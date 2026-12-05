#!/bin/bash

# parse-devcontainer.sh parses the devcontainer templates and sets template variables. config
# customizations are pushed to cloud metadata.

set -o errexit
set -o nounset
set -o pipefail
set -o xtrace
# shellcheck source=/dev/null
source "$(dirname "${BASH_SOURCE[0]}")/container-utils.sh"

function usage {
  echo "Usage: $0 <path/to/devcontainer> <gcp/aws> <login>"
  echo "  devcontainer_path: folder directory of the devcontainer."
  echo "  cloud: gcp or aws."
  echo "  login: whether the user is logged into the workbench on startup."
  echo "  container_image: the container image to use."
  echo "  container_port: the port to expose."
  exit 1
}

calculate_container_memory_limit() {
    # Query total system memory in bytes
    local total_mem_bytes
    total_mem_bytes=$(awk '/^MemTotal:/ {print $2 * 1024}' /proc/meminfo)
    local total_mem_mb=$((total_mem_bytes / 1024 / 1024))

    # Reserve memory for host OS, proxy-agent, fluent-bit, and other system processes.
    # Reserve 10% of total memory, floored at 1GB and capped at 4GB.
    local reserved_10pct=$((total_mem_mb * 10 / 100))
    local reserved_mb=$((reserved_10pct > 1024 ? reserved_10pct : 1024))
    reserved_mb=$((reserved_mb > 4096 ? 4096 : reserved_mb))

    # Container gets total - reserved
    local container_mem_limit_mb=$((total_mem_mb - reserved_mb))

    # Validate that the container memory limit is not negative
    # If negative or zero, don't set a memory limit (let container use available memory)
    if [[ "${container_mem_limit_mb}" -le 0 ]]; then
        echo "WARNING: Calculated container memory limit is ${container_mem_limit_mb}MB (negative or zero)" >&2
        echo "WARNING: Total memory: ${total_mem_mb}MB, Reserved: ${reserved_mb}MB" >&2
        echo "WARNING: Not setting a memory limit - container will use available system memory" >&2
        echo "System memory: ${total_mem_mb}MB, Reserved for host: ${reserved_mb}MB, Container memory limit: none" >&2
        echo ""  # Return empty string (no limit)
    else
        echo "System memory: ${total_mem_mb}MB, Reserved for host: ${reserved_mb}MB, Container memory limit: ${container_mem_limit_mb}m" >&2
        echo "${container_mem_limit_mb}m"  # Return the limit
    fi
}

replace_template_options() {
    local TEMPLATE_PATH="$1"

    echo "replacing templateOptions in ${TEMPLATE_PATH}"
    sed -i "s|\${templateOption:login}|${LOGIN}|g" "${TEMPLATE_PATH}"
    sed -i "s|\${templateOption:cloud}|${CLOUD}|g" "${TEMPLATE_PATH}"
    sed -i "s|\${templateOption:containerImage}|${CONTAINER_IMAGE}|g" "${TEMPLATE_PATH}"
    sed -i "s|\${templateOption:containerPort}|${CONTAINER_PORT}|g" "${TEMPLATE_PATH}"
    sed -i "s|\${templateOption:shmSize}|${SHM_SIZE}|g" "${TEMPLATE_PATH}"

    # Handle memory limit - delete the line if empty
    if [[ -z "${CONTAINER_MEM_LIMIT}" ]]; then
        sed -i "/\${templateOption:memoryLimit}/d" "${TEMPLATE_PATH}"
    else
        sed -i "s|\${templateOption:memoryLimit}|${CONTAINER_MEM_LIMIT}|g" "${TEMPLATE_PATH}"
    fi
}

nvidia_gpu_attached() {
    # True when the VM has an NVIDIA display or 3D controller on the PCI bus. Read from
    # sysfs, which lists attached hardware whether or not its driver is loaded.
    local device
    for device in "${GPU_PCI_DEVICES:-/sys/bus/pci/devices}"/*; do
        [[ -r "${device}/vendor" && -r "${device}/class" ]] || continue
        if [[ "$(< "${device}/vendor")" == 0x10de && "$(< "${device}/class")" == 0x03* ]]; then
            return 0
        fi
    done
    return 1
}

detect_gpu() {
    # Returns 0 when NVIDIA GPUs are usable, 1 when the VM has none, and 2 when a GPU
    # is attached but its driver did not come up in time.
    #
    # The driver is loaded by a separate boot service that can still be running when
    # this script starts, for example on the first boot after a host OS update, when
    # it is rebuilt for the new kernel. A failing nvidia-smi alone therefore does not
    # mean the VM has no GPU: treating it that way recreates application-server
    # without the GPU runtime on a VM that has, and is billed for, GPUs.
    local waited=0
    local -r limit="${GPU_DRIVER_WAIT_SECONDS:-600}" interval="${GPU_DRIVER_POLL_SECONDS:-10}"

    if nvidia-smi > /dev/null 2>&1; then
        return 0
    fi
    if ! nvidia_gpu_attached; then
        return 1
    fi
    echo "NVIDIA GPU attached but nvidia-smi is not ready; waiting up to ${limit}s for the driver" >&2
    while (( waited < limit )); do
        sleep "${interval}"
        waited=$(( waited + interval ))
        if nvidia-smi > /dev/null 2>&1; then
            echo "NVIDIA driver ready after ${waited}s" >&2
            return 0
        fi
    done
    return 2
}

handle_container_state_changed() {
    # Each argument is a "key=value" pair representing current container state.
    # Removes application-server if any value has changed since last run.
    local rebuild=false id

    if [[ ! -f "${CONTAINER_STATE_FILE}" ]]; then
        echo "First run, initializing container state"
        rebuild=true
    else
        local pair key value previous_pair
        for pair in "$@"; do
            key="${pair%%=*}"
            value="${pair#*=}"
            # sed succeeds when a key is absent from an older state file.
            # Compare full pairs so a missing key differs from an empty value.
            previous_pair="$(sed -n "/^${key}=/p" "${CONTAINER_STATE_FILE}")"
            if [[ "${pair}" != "${previous_pair}" ]]; then
                echo "Container state changed: ${key} from ${previous_pair#*=} to ${value}"
                rebuild=true
            fi
        done
    fi

    if [[ "${rebuild}" == "true" ]]; then
        id=$(get_application_container)
        [[ -z "$id" ]] || docker rm -f "$id"
    fi

    printf '%s\n' "$@" > "${CONTAINER_STATE_FILE}"
}

update_container_memory_limit() {
    # Applies a changed memory limit in place. Recreating application-server on
    # a VM resize would discard its writable layer, including home directories.
    local previous_pair="$1" pair="$2" limit="${2#*=}" id

    if [[ "${pair}" != "${previous_pair}" ]]; then
        id=$(get_application_container)
        if [[ -n "${id}" && -n "${limit}" ]]; then
            echo "Container memory limit changed from ${previous_pair#*=} to ${limit}"
            # Compose leaves swap unset, which Docker treats as twice the memory limit.
            if ! docker update --memory "${limit}" --memory-swap "$(( ${limit%m} * 2 ))m" "${id}"; then
                # Leave the limit unrecorded so the next boot retries.
                echo "WARNING: failed to update application-server memory limit" >&2
                return 0
            fi
        elif [[ -n "${id}" ]]; then
            echo "WARNING: no memory limit computed, keeping the existing application-server limit" >&2
        fi
    fi

    printf '%s\n' "${pair}" >> "${CONTAINER_STATE_FILE}"
}

apply_gpu_runtime() {
    local DOCKER_COMPOSE_PATH="$1"
    local GPU_RUNTIME_BLOCK_PATH="$2"
    local TEMP_COMPOSE_PATH="${DOCKER_COMPOSE_PATH}.tmp"
    local SERVICE="${3:-app}"

    echo "Applying GPU runtime configuration in ${DOCKER_COMPOSE_PATH}"

    # Insert GPU reservations into the application service, including virtual-browser backends.
    awk -v gpu_config_path="$GPU_RUNTIME_BLOCK_PATH" -v service="$SERVICE" '
    $0 ~ "^[[:space:]]*" service ":" {
        print $0;                         # Print the service line as-is
        system("cat " gpu_config_path);   # Insert the GPU runtime block by reading from the specified file
        print "";                        # Separate the next line even if the snippet has no final newline
        next;
    }
    {
        print $0;                         # For all other lines, print them unchanged
    }
    ' "${DOCKER_COMPOSE_PATH}" > "${TEMP_COMPOSE_PATH}"  # Redirect output to a temporary file

    # Replace the original docker-compose.yaml file with the modified temporary file
    mv "${TEMP_COMPOSE_PATH}" "${DOCKER_COMPOSE_PATH}"
}

apply_host_log_mount() {
    local DOCKER_COMPOSE_PATH="$1"
    local SERVICE="${2:-app}"

    echo "Applying host-visible log mount in ${DOCKER_COMPOSE_PATH}"

    # Appends to the volumes list via yq; a text-splice like apply_gpu_runtime's would create
    # a duplicate "volumes:" key and fail Compose parsing wherever an app already has one.
    # --user root: the yq image's default user can't write the root-owned compose file.
    docker run --rm --user root -v "${DOCKER_COMPOSE_PATH}:/compose.yaml" \
        mikefarah/yq@sha256:4b3d9475d65571d28cbb19544d3820ec2945e4c8b2f18279394282b8dc3a592e \
        -i ".services.${SERVICE}.volumes += [\"/var/log/workbench:/var/log/workbench\"]" \
        /compose.yaml
}

# Check that the required arguments are provided: devcontainer_path, cloud, login
if [[ $# -lt 3 ]]; then
    usage
fi

DEVCONTAINER_PATH=$(cd "$1" && pwd)
readonly DEVCONTAINER_PATH
readonly CLOUD="$2"
readonly LOGIN="$3"
readonly CONTAINER_IMAGE="${4:-debian:trixie}"
readonly CONTAINER_PORT="${5:-8080}"

readonly DEVCONTAINER_STARTUPSCRIPT_PATH='/home/core/devcontainer/startupscript'
readonly DEVCONTAINER_FEATURES_PATH='/home/core/devcontainer/features/src'
readonly NVIDIA_RUNTIME_PATH="${DEVCONTAINER_PATH}/startupscript/butane/nvidia-runtime.yaml"
readonly CONTAINER_STATE_FILE="/home/core/container-state"

if [[ -f "${DEVCONTAINER_PATH}/.devcontainer.json" ]]; then
  DEVCONTAINER_CONFIG_PATH="${DEVCONTAINER_PATH}/.devcontainer.json"
elif [[ -f "${DEVCONTAINER_PATH}/.devcontainer/devcontainer.json" ]]; then
  DEVCONTAINER_CONFIG_PATH="${DEVCONTAINER_PATH}/.devcontainer/devcontainer.json"
else
  echo "No devcontainer config file found." >&2
  exit 1
fi
readonly DEVCONTAINER_CONFIG_PATH

readonly DEVCONTAINER_DOCKER_COMPOSE_PATH="${DEVCONTAINER_PATH}/docker-compose.yaml"

# On first run, copy existing .devcontainer.json and docker-compose.yaml to template files
# On subsequent runs, the template files will be used to replace the original files
# so that if arguments change, they are properly applied to the original template files
if [[ ! -f "${DEVCONTAINER_CONFIG_PATH}.template" ]]; then
    cp "${DEVCONTAINER_CONFIG_PATH}" "${DEVCONTAINER_CONFIG_PATH}.template"
else
    cp "${DEVCONTAINER_CONFIG_PATH}.template" "${DEVCONTAINER_CONFIG_PATH}"
fi
sed -i "1s|^|// DO NOT EDIT: generated from ${DEVCONTAINER_CONFIG_PATH}.template on startup; edits will be overwritten.\n|" "${DEVCONTAINER_CONFIG_PATH}"
if [[ -f "${DEVCONTAINER_DOCKER_COMPOSE_PATH}" ]]; then
  if [[ ! -f "${DEVCONTAINER_DOCKER_COMPOSE_PATH}.template" ]]; then
    cp "${DEVCONTAINER_DOCKER_COMPOSE_PATH}" "${DEVCONTAINER_DOCKER_COMPOSE_PATH}.template"
  else
    cp "${DEVCONTAINER_DOCKER_COMPOSE_PATH}.template" "${DEVCONTAINER_DOCKER_COMPOSE_PATH}"
  fi
  sed -i "1s|^|# DO NOT EDIT: generated from ${DEVCONTAINER_DOCKER_COMPOSE_PATH}.template on startup; edits will be overwritten.\n|" "${DEVCONTAINER_DOCKER_COMPOSE_PATH}"
fi

# Copy devcontainer post-startup scripts into the devcontainer folder so they
# can be accessed by the devcontainer.json, but avoid creating a subdirectory
# if the target directory already contains the files.
if [[ -d "${DEVCONTAINER_STARTUPSCRIPT_PATH}" ]]; then
    rsync -a --ignore-existing "${DEVCONTAINER_STARTUPSCRIPT_PATH}" "${DEVCONTAINER_PATH}"
fi

# Copy devcontainer features into the devcontainer folder, ignoring existing
# files.
if [[ -d "${DEVCONTAINER_FEATURES_PATH}" ]]; then
    mkdir -p "${DEVCONTAINER_PATH}/.devcontainer/features"
    # Append a trailing slash to the source path to ensure rsync copies the
    # contents rather than the directory itself.
    rsync -a --ignore-existing "${DEVCONTAINER_FEATURES_PATH}/" "${DEVCONTAINER_PATH}/.devcontainer/features"
fi

# shellcheck source=/dev/null
source '/home/core/metadata-utils.sh'
SHM_SIZE="$(get_metadata_value "shm-size" "")"
if [[ -z "${SHM_SIZE}" ]]; then
    SHM_SIZE="$(get_guest_attribute "config/shm-size" "")"
fi
if [[ ! "${SHM_SIZE}" =~ ^[0-9]+[bBkKmMgG][bB]?$ ]]; then
    echo "WARNING: invalid shm-size '${SHM_SIZE}', using default 64m" >&2
    SHM_SIZE="64m"
fi
readonly SHM_SIZE

# Calculate memory limit for the application container
CONTAINER_MEM_LIMIT=$(calculate_container_memory_limit)
readonly CONTAINER_MEM_LIMIT

# Substitute template options in devcontainer.json and docker-compose.yaml
replace_template_options "${DEVCONTAINER_CONFIG_PATH}"
if [[ -f "${DEVCONTAINER_DOCKER_COMPOSE_PATH}" ]]; then
    replace_template_options "${DEVCONTAINER_DOCKER_COMPOSE_PATH}"
fi

gpu_exists=$(detect_gpu; echo $?)
if [[ "${gpu_exists}" == "2" ]]; then
    # Fail before container-state is written: continuing would record "no GPU", remove
    # application-server, and leave the app reporting as running with no usable GPU.
    readonly GPU_ERROR="An NVIDIA GPU is attached to this VM but its driver did not load. Try stopping and starting the app."
    echo "ERROR: ${GPU_ERROR}" >&2
    set_metadata "startup_script/message" "${GPU_ERROR}"
    exit 1
fi
readonly JSONC_STRIP_COMMENTS=/home/core/jsoncStripComments.mjs
APP_SERVICE=$("${JSONC_STRIP_COMMENTS}" < "${DEVCONTAINER_CONFIG_PATH}" |
    jq -r '.service')

# Apply GPU runtime configuration if GPU is present
if [[ "${gpu_exists}" == "0" ]]; then
    echo "NVIDIA GPU detected, applying GPU runtime configuration"
    apply_gpu_runtime "${DEVCONTAINER_DOCKER_COMPOSE_PATH}" "${NVIDIA_RUNTIME_PATH}" "${APP_SERVICE}"
else
    echo "No NVIDIA GPU detected, skipping GPU runtime configuration"
fi

# Unlike GPU, mount the shared host-log directory unconditionally.
if [[ -f "${DEVCONTAINER_DOCKER_COMPOSE_PATH}" ]]; then
    apply_host_log_mount "${DEVCONTAINER_DOCKER_COMPOSE_PATH}" "${APP_SERVICE}"
fi

echo 'publishing devcontainer.json to metadata'
DEVCONTAINER_CUSTOMIZATIONS="$("${JSONC_STRIP_COMMENTS}" < "${DEVCONTAINER_CONFIG_PATH}" | jq -c .customizations.workbench)"
readonly DEVCONTAINER_CUSTOMIZATIONS
set_metadata 'devcontainer/customizations' "${DEVCONTAINER_CUSTOMIZATIONS}"

# Restoring an airlocked snapshot uses its installed features without registry access.
if [[ $(jq -r '.AIRLOCK_ENABLED // false' <<< "$DEVCONTAINER_CUSTOMIZATIONS") == true ]] &&
    docker image inspect workbench-local-snapshot:devcontainer >/dev/null 2>&1; then
    echo "Using initial snapshot; skipping OCI feature prefetch"
else
    /home/core/prefetch-oci-features.sh "${DEVCONTAINER_CONFIG_PATH}" || \
        echo "WARNING: prefetch-oci-features.sh failed, continuing with remote features" >&2
fi

# Convert secrets.yml to JSON for use by credential helpers and provide-secrets
rm -f /home/core/secrets.json
SECRETS_YML="${DEVCONTAINER_PATH}/secrets.yml"
if [[ -f "${SECRETS_YML}" ]]; then
  echo "Converting ${SECRETS_YML} to /home/core/secrets.json"
  docker run --rm -v "${SECRETS_YML}:/secrets.yml:ro" \
    mikefarah/yq@sha256:4b3d9475d65571d28cbb19544d3820ec2945e4c8b2f18279394282b8dc3a592e -o=json '.secrets' /secrets.yml > /home/core/secrets.json
fi

# Read before handle_container_state_changed rewrites the state file.
applied_mem_limit="$(sed -n '/^mem-limit=/p' "${CONTAINER_STATE_FILE}" 2>/dev/null || true)"
# GPU and shm-size can only change by recreating application-server.
handle_container_state_changed "gpu=${gpu_exists}" "shm-size=${SHM_SIZE}"
update_container_memory_limit "${applied_mem_limit}" "mem-limit=${CONTAINER_MEM_LIMIT}"
