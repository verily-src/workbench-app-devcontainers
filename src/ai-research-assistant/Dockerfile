FROM lscr.io/linuxserver/code-server@sha256:79319c17d3ff708aa444eab426651e9979a768388c7e911ea7efb56bc096ac7b

# What this app adds to code-server itself. The Vertex AI proxy, the policy compiler, the
# sandbox commands and the OpenCode harness are devcontainer features (.devcontainer.json),
# installed into this image after it: features/src/vertex-model, ai-policy, agent-sandbox and
# opencode-harness.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git jq openjdk-17-jre-headless \
        python3 python3-pip python3-venv python3-yaml ripgrep \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /config/extensions /config/.cache \
    && chown -R abc:abc /config

# For the user's own code against the model's OpenAI-compatible API on port 8000, and a Python
# project tool.
RUN pip install --break-system-packages openai uv

# Re-assert ownership after every root layer, in case one of them wrote to
# /config through the image-wide HOME=/config.
RUN chown -R abc:abc /config

USER abc
ENV HOME=/config

RUN /app/code-server/bin/code-server --extensions-dir /config/extensions --install-extension ms-python.python \
    && mkdir -p /config/data/User \
    && echo '{"workbench.colorTheme":"Default Dark Modern"}' > /config/data/User/settings.json

USER root
WORKDIR /config
