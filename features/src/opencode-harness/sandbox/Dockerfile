# Sandbox image for OpenCode (the opencode-harness feature). The app's compose file builds it
# from the app folder, where the platform puts the features under .devcontainer/features/.
FROM debian:bookworm-slim@sha256:7ff6ba31527b9e336162fa061746c366c4b2032f4d2cff2078bea43f78efe3f8

# The release asset and its checksum belong to one version: change both together (the sha256 is
# GitHub's own digest of the asset).
ARG OPENCODE_VERSION=1.18.22
ARG OPENCODE_SHA256=122d05c267497e1802a6b65e61318e288653b08730b79b96814e5adb626849a7

# iproute2 is required by OpenShell for full network namespace isolation.
RUN apt-get update \
    && apt-get install -y --no-install-recommends bash ca-certificates curl git iproute2 jq less \
        procps python3 python3-venv ripgrep \
    && rm -rf /var/lib/apt/lists/*

# The release's glibc linux-x64-baseline build, which runs on any x86-64 CPU, checked against
# the pinned sha256. The policy names the real binary path,
# /opt/opencode/.opencode/bin/opencode.
RUN [ "$(uname -m)" = x86_64 ] || { echo "the OpenCode release pinned here is x86-64 only" >&2; exit 1; } \
    && curl -fsSL -o /tmp/opencode.tar.gz \
        "https://github.com/anomalyco/opencode/releases/download/v${OPENCODE_VERSION}/opencode-linux-x64-baseline.tar.gz" \
    && echo "${OPENCODE_SHA256}  /tmp/opencode.tar.gz" | sha256sum -c - \
    && install -d /opt/opencode/.opencode/bin \
    && tar -xzf /tmp/opencode.tar.gz -C /opt/opencode/.opencode/bin opencode \
    && rm /tmp/opencode.tar.gz \
    && chmod -R a+rX /opt/opencode \
    && ln -s /opt/opencode/.opencode/bin/opencode /usr/local/bin/opencode \
    && HOME=/tmp opencode --version

# Google client libraries for data access. The venv's python is the real /usr/bin/python3.11
# the data rules name.
RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir google-cloud-bigquery==3.46.2 google-cloud-storage==3.17.1 requests==2.34.2 \
    && chmod -R a+rX /opt/venv

# From the agent-sandbox feature: the agent's instructions, the self-test's probe and the
# Cloud Storage helper (into the venv, so `import wbstorage` works).
COPY .devcontainer/features/agent-sandbox/sandbox/instructions.md /opt/agent-sandbox/instructions.md
COPY .devcontainer/features/agent-sandbox/sandbox/data-probe.py /opt/agent-sandbox/data-probe.py
COPY .devcontainer/features/agent-sandbox/sandbox/wbstorage.py /opt/venv/lib/python3.11/site-packages/wbstorage.py
# Dataset survey helper (`import wbdata`, `python -m wbdata survey`).
COPY .devcontainer/features/agent-sandbox/sandbox/wbdata.py /opt/venv/lib/python3.11/site-packages/wbdata.py

# /sandbox is the only writable directory besides /tmp, so it is also HOME.
RUN useradd --uid 1500 --home-dir /sandbox --create-home --shell /bin/bash sandbox \
    && install -d -o sandbox -g sandbox /sandbox/work

# The agent's skills, where OpenCode looks for global skills ($HOME/.config/opencode/skills).
# Root-owned and read-only, so the agent cannot rewrite a policy skill. Its folder is sticky and
# world-writable, as /tmp is: OpenCode can still write its own files there, but the agent cannot
# rename or delete the root-owned skills. The rules themselves are also in the root-owned
# instructions.md, so replacing the whole folder does not remove them.
RUN install -d -o sandbox -g sandbox /sandbox/.config \
    && install -d -m 1777 /sandbox/.config/opencode
COPY .devcontainer/features/agent-sandbox/sandbox/skills /sandbox/.config/opencode/skills

# Turn off the OpenCode features that would reach the internet. `sandbox exec` doesn't pass
# these on, so the harness file sets them again; here they apply to `docker run`.
ENV HOME=/sandbox \
    OPENCODE_DISABLE_AUTOUPDATE=true \
    OPENCODE_DISABLE_MODELS_FETCH=true \
    OPENCODE_DISABLE_LSP_DOWNLOAD=true \
    OPENCODE_DISABLE_DEFAULT_PLUGINS=true \
    OPENCODE_DISABLE_SHARE=true \
    OPENCODE_DISABLE_CLAUDE_CODE=true

USER sandbox
WORKDIR /sandbox/work
