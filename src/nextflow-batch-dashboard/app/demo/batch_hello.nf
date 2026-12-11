#!/usr/bin/env nextflow
// Demo: Nextflow runs on the app VM (local executor, local work dir, no S3 for staging) and its one
// process submits a plain AWS Batch job and waits for it. The Batch job itself never touches S3.
nextflow.enable.dsl = 2

params.queue    = null
params.jobdef   = null
params.workspace = null
params.region   = 'us-east-1'
params.greeting = 'Hello from AWS Batch via Nextflow'

process BATCH_HELLO {
    publishDir 'results', mode: 'copy'

    input:
    val greeting

    output:
    path 'batch_result.txt'

    script:
    """
    set -euo pipefail
    OVERRIDES='{"command":["sh","-c","echo ${greeting}"]}'
    JOB_ID=\$(aws batch submit-job --region ${params.region} --job-name nfdash-nf-hello \\
      --job-queue ${params.queue} --job-definition ${params.jobdef} \\
      --container-overrides "\$OVERRIDES" --tags WorkspaceId=${params.workspace} \\
      --query jobId --output text)
    echo "Submitted Batch job \$JOB_ID"
    while true; do
      STATUS=\$(aws batch describe-jobs --region ${params.region} --jobs "\$JOB_ID" --query 'jobs[0].status' --output text)
      echo "Batch job \$JOB_ID status: \$STATUS"
      case "\$STATUS" in
        SUCCEEDED) break ;;
        FAILED) aws batch describe-jobs --region ${params.region} --jobs "\$JOB_ID" --query 'jobs[0].[statusReason,container.exitCode,container.reason]' --output text >&2; exit 1 ;;
      esac
      sleep 10
    done
    aws batch describe-jobs --region ${params.region} --jobs "\$JOB_ID" \\
      --query 'jobs[0].[jobId,status,container.exitCode]' --output text > batch_result.txt
    """
}

workflow {
    BATCH_HELLO(Channel.of(params.greeting))
}
