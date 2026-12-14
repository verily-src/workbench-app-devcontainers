FROM us-west2-docker.pkg.dev/shared-pub-buckets-94mvrf/workbench-artifacts/app-workbench-jupyter@sha256:9ec15a3039b8630b4e26b0cc175f2535a6f57f867a8558a2925fd92654e18530 

# Install jupyter extensions
RUN --mount=type=bind,from=jupyter-extension-builder,source=/dist,target=/tmp/extensions \
    /tmp/extensions/setup.sh

# Remove sudo access
USER root
RUN rm -f /etc/sudoers.d/jupyter
USER jupyter
