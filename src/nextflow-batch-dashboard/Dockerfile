# Nextflow head process + the dashboard backend run in this one container. Nextflow's native
# `awsbatch` executor fans work out to AWS Batch; there is no separate head job.
FROM python:3.12-slim-bookworm

ARG NXF_VER=25.10.2

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        ca-certificates curl git jq unzip bash procps sudo wget tar fuse gnupg openssh-client default-jre-headless && \
    rm -rf /var/lib/apt/lists/*

# Nextflow (pinned to the version the Workbench workflow manager uses on GCP).
RUN cd /tmp && curl -fsSL https://get.nextflow.io | NXF_VER="${NXF_VER}" bash && \
    mv /tmp/nextflow /usr/local/bin/nextflow && chmod 755 /usr/local/bin/nextflow && \
    NXF_VER="${NXF_VER}" nextflow -version

# AWS CLI v2 (used by the run wrapper to mirror logs to the output bucket).
RUN curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-$(uname -m).zip" -o /tmp/awscliv2.zip && \
    unzip -q /tmp/awscliv2.zip -d /tmp && /tmp/aws/install && rm -rf /tmp/aws /tmp/awscliv2.zip

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY static ./static

ENV NXF_VER=${NXF_VER} \
    NXF_HOME=/root/work/nextflow-dashboard/.nextflow \
    PYTHONUNBUFFERED=1

EXPOSE 8080
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
