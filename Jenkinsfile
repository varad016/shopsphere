pipeline {
    agent any

    options {
        skipDefaultCheckout()
        disableConcurrentBuilds()
        timeout(time: 45, unit: 'MINUTES')
        buildDiscarder(logRotator(numToKeepStr: '10'))
    }

    environment {
        CI_PREFIX = "shopsphere-ci-${env.BUILD_NUMBER}"
        AWS_REGION = "ap-south-1"
    }

    stages {
        stage('Checkout') {
            steps {
                checkout scm
            }
        }

        stage('Lint') {
            steps {
                sh '''
                    docker run --rm \
                        --name "$CI_PREFIX-lint" \
                        --user "$(id -u):$(id -g)" \
                        -e HOME=/tmp \
                        -v "$PWD:/workspace:ro" \
                        -w /workspace \
                        python:3.12-slim \
                        sh -ec '
                            python -m venv /tmp/lint-env
                            /tmp/lint-env/bin/pip install ruff==0.8.6
                            /tmp/lint-env/bin/ruff check --no-cache .
                        '
                '''
            }
        }

        stage('Start Test Infrastructure') {
            steps {
                sh '''
                    docker network create "$CI_PREFIX"

                    docker run -d \
                        --name "$CI_PREFIX-postgres" \
                        --network "$CI_PREFIX" \
                        --network-alias postgres \
                        -e POSTGRES_USER=postgres \
                        -e POSTGRES_PASSWORD=test \
                        -e POSTGRES_DB=postgres \
                        postgres:16

                    docker run -d \
                        --name "$CI_PREFIX-redis" \
                        --network "$CI_PREFIX" \
                        --network-alias redis \
                        redis:7-alpine

                    docker run -d \
                        --name "$CI_PREFIX-elasticmq" \
                        --network "$CI_PREFIX" \
                        --network-alias elasticmq \
                        softwaremill/elasticmq-native@sha256:e4580ab9ad1bd5cd37b4ba04911bc5ccc8cd2d9ab4de56ece65acee71c24e05c
                '''
            }
        }

        stage('Initialize Test Databases') {
            steps {
                timeout(time: 2, unit: 'MINUTES') {
                    sh '''
                        until docker exec "$CI_PREFIX-postgres" \
                            pg_isready -h 127.0.0.1 -U postgres -d postgres; do
                            sleep 2
                        done

                        until docker exec "$CI_PREFIX-redis" \
                            redis-cli ping | grep -qx PONG; do
                            sleep 2
                        done

                        for db in shop_test catalog_test order_test notification_test
                        do
                            docker exec -e PGPASSWORD=test "$CI_PREFIX-postgres" \
                                psql -h 127.0.0.1 -U postgres -d postgres \
                                -v ON_ERROR_STOP=1 -c "CREATE DATABASE $db;"
                        done
                    '''
                }
            }
        }

        stage('Verify ElasticMQ') {
            steps {
                timeout(time: 3, unit: 'MINUTES') {
                    sh '''
                        docker run --rm \
                            --name "$CI_PREFIX-sqs-check" \
                            --network "$CI_PREFIX" \
                            -e AWS_ACCESS_KEY_ID=test \
                            -e AWS_SECRET_ACCESS_KEY=test \
                            -e AWS_DEFAULT_REGION=us-east-1 \
                            -e AWS_EC2_METADATA_DISABLED=true \
                            -e AWS_MAX_ATTEMPTS=1 \
                            --entrypoint /bin/sh \
                            amazon/aws-cli:2.34.17 \
                            -ec '
                                until aws --endpoint-url http://elasticmq:9324 \
                                    --cli-connect-timeout 2 \
                                    --cli-read-timeout 2 \
                                    sqs list-queues --no-cli-pager; do
                                    sleep 2
                                done
                            '
                    '''
                }
            }
        }

        stage('Run Tests') {
            steps {
                timeout(time: 30, unit: 'MINUTES') {
                    sh '''
                        docker run --rm \
                            --name "$CI_PREFIX-tests" \
                            --network "$CI_PREFIX" \
                            --user "$(id -u):$(id -g)" \
                            -e HOME=/tmp \
                            -e AWS_EC2_METADATA_DISABLED=true \
                            -e TEST_REDIS_URL=redis://redis:6379/1 \
                            -e TEST_SQS_ENDPOINT_URL=http://elasticmq:9324 \
                            -e TEST_CATALOG_DATABASE_URL=postgresql+asyncpg://postgres:test@postgres:5432/catalog_test \
                            -e TEST_INVENTORY_DATABASE_URL=postgresql+asyncpg://postgres:test@postgres:5432/shop_test \
                            -v "$PWD:/workspace:ro" \
                            python:3.12-slim \
                            sh -ec '
                                mkdir -p /tmp/shopsphere
                                cp -R /workspace/services /workspace/frontend /workspace/ruff.toml /tmp/shopsphere/
                                cd /tmp/shopsphere

                                for service in inventory catalog order notification-worker
                                do
                                    (
                                        cd "services/$service"
                                        python -m venv .venv
                                        .venv/bin/pip install --no-cache-dir -r requirements-dev.txt
                                    )
                                done

                                run_test() {
                                    (
                                        cd "services/$1"
                                        TEST_DATABASE_URL="postgresql+asyncpg://postgres:test@postgres:5432/$2" \
                                            .venv/bin/pytest -v
                                    )
                                }

                                run_test inventory shop_test
                                run_test catalog catalog_test
                                run_test order order_test
                                run_test notification-worker notification_test

                                services/catalog/.venv/bin/pytest -v frontend/tests/test_frontend.py
                            '
                    '''
                }
            }
        }

        stage('Stop Test Infrastructure') {
            steps {
                sh '''
                    docker rm -fv \
                        "$CI_PREFIX-postgres" \
                        "$CI_PREFIX-redis" \
                        "$CI_PREFIX-elasticmq"

                    docker network rm "$CI_PREFIX"
                '''
            }
        }

        stage('Build Docker Images') {
            steps {
                sh '''
                    IMAGE_TAG="$(git rev-parse HEAD)-${BUILD_NUMBER}"

                    docker build \
                        -t "shopsphere/frontend:$IMAGE_TAG" \
                        ./frontend

                    for service in catalog order inventory notification-worker
                    do
                        docker build \
                            -t "shopsphere/$service:$IMAGE_TAG" \
                            "./services/$service"
                    done
                '''
            }
        }

        stage('Trivy Security Scan') {
            steps {
                sh '''
                    IMAGE_TAG="$(git rev-parse HEAD)-${BUILD_NUMBER}"

                    for service in frontend catalog order inventory notification-worker
                    do
                        echo "Scanning $service image"

                        trivy image \
                            --image-src docker \
                            --scanners vuln \
                            --severity HIGH,CRITICAL \
                            --exit-code 1 \
                            "shopsphere/$service:$IMAGE_TAG"
                    done
                '''
            }
        }

        stage('Authenticate with ECR') {
            steps {
                script {
                    env.AWS_ACCOUNT_ID = sh(
                        script: 'aws sts get-caller-identity --query Account --output text',
                        returnStdout: true
                    ).trim()

                    if (!(env.AWS_ACCOUNT_ID ==~ /^\d{12}$/)) {
                        error("Invalid AWS account ID returned by STS: '${env.AWS_ACCOUNT_ID}'")
                    }

                    env.ECR_REGISTRY = "${env.AWS_ACCOUNT_ID}.dkr.ecr.${env.AWS_REGION}.amazonaws.com"
                }

                sh '''#!/bin/bash
                    set -e
                    set -o pipefail

                    aws ecr get-login-password --region "$AWS_REGION" |
                        docker login \
                            --username AWS \
                            --password-stdin "$ECR_REGISTRY"
                '''
            }
        }

        stage('Push Docker Images') {
            steps {
                sh '''
                    IMAGE_TAG="$(git rev-parse HEAD)-${BUILD_NUMBER}"

                    for service in frontend catalog order inventory notification-worker
                    do
                        LOCAL_IMAGE="shopsphere/$service:$IMAGE_TAG"
                        ECR_IMAGE="$ECR_REGISTRY/shopsphere/$service:$IMAGE_TAG"

                        echo "Pushing $ECR_IMAGE"

                        docker tag "$LOCAL_IMAGE" "$ECR_IMAGE"
                        docker push "$ECR_IMAGE"
                    done
                '''
            }
        }

        stage('Update GitOps Repository') {
            environment {
                GITOPS_REPO_URL    = 'https://github.com/varad016/shopsphere-gitops.git'
                GITOPS_BRANCH      = 'main'
                GITOPS_VALUES_FILE = 'helm/shopsphere/values-production.yaml'
            }
            steps {
                withCredentials([
                    gitUsernamePassword(
                        credentialsId: 'shopsphere-gitops',
                        gitToolName: 'Default'
                    )
                ]) {
                    sh '''#!/bin/bash
                        set -euo pipefail

                        : "${ECR_REGISTRY:?ECR_REGISTRY is not set}"
                        IMAGE_TAG="$(git rev-parse HEAD)-${BUILD_NUMBER}"
                        export IMAGE_TAG

                        if [[ ! "$IMAGE_TAG" =~ ^[0-9a-f]{40}-[0-9]+$ ]]; then
                            echo "ERROR: Unexpected IMAGE_TAG format: '$IMAGE_TAG'" >&2
                            exit 1
                        fi

                        GITOPS_DIR="$(mktemp -d)"
                        trap 'rm -rf "$GITOPS_DIR"' EXIT

                        GIT_TERMINAL_PROMPT=0 git clone \
                            --branch "$GITOPS_BRANCH" \
                            --single-branch \
                            "$GITOPS_REPO_URL" \
                            "$GITOPS_DIR"

                        VALUES_PATH="$GITOPS_DIR/$GITOPS_VALUES_FILE"
                        export VALUES_PATH

                        python3 - <<'EOF'
import os
import re
import sys

values_path = os.environ["VALUES_PATH"]
expected_registry = os.environ["ECR_REGISTRY"]
new_tag = os.environ["IMAGE_TAG"]

if not os.path.isfile(values_path):
    sys.exit(f"ERROR: Target values file not found: {values_path}")

with open(values_path, "r", encoding="utf-8", newline="") as f:
    raw = f.read()

if not raw.strip():
    sys.exit(f"ERROR: Target values file is empty: {values_path}")

lines = raw.splitlines(keepends=True)

def split_ending(line: str) -> tuple[str, str]:
    crlf = chr(13) + chr(10)
    lf = chr(10)
    if line.endswith(crlf):
        return line[:-2], crlf
    if line.endswith(lf):
        return line[:-1], lf
    return line, ""

def parse_scalar(raw_val: str, field: str, lineno: int) -> tuple[str, str, str]:
    """Return (value, quote_char_or_empty, trailing_suffix_with_comment)."""
    bs = chr(92)
    tab = chr(9)
    ws = " " + tab
    if not raw_val:
        sys.exit(f"ERROR: Missing scalar value for global.{field} on line {lineno}")
    if raw_val[0] in ("|", ">", "{", "[", "&", "*"):
        sys.exit(f"ERROR: global.{field} on line {lineno} must be a plain or quoted scalar")

    if raw_val[0] in ('"', "'"):
        q = raw_val[0]
        i = 1
        while i < len(raw_val):
            if q == '"' and raw_val[i] == bs:
                i += 2
                continue
            if raw_val[i] == q:
                val = raw_val[1:i]
                tail = raw_val[i + 1:]
                if tail.strip() and not tail.lstrip().startswith("#"):
                    sys.exit(f"ERROR: Unexpected trailing content for global.{field} on line {lineno}")
                return val, q, tail
            i += 1
        sys.exit(f"ERROR: Unterminated quote for global.{field} on line {lineno}")

    # Unquoted scalar: inline comment starts at whitespace followed by '#'
    comment_idx = None
    for i, ch in enumerate(raw_val):
        if ch == "#" and i > 0 and raw_val[i - 1] in ws:
            comment_idx = i
            while comment_idx > 0 and raw_val[comment_idx - 1] in ws:
                comment_idx -= 1
            break
    if comment_idx is not None:
        val = raw_val[:comment_idx].rstrip(ws)
        tail = raw_val[comment_idx:]
    else:
        val = raw_val.rstrip(ws)
        tail = ""
    if not val:
        sys.exit(f"ERROR: Empty value for global.{field} on line {lineno}")
    return val, "", tail

tab = chr(9)
space_tab = " " + tab
seen_doc_start = False
global_count = 0
in_global = False
global_indent = None
registry_matches = []
tag_matches = []
current_global_key = None

key_re = re.compile(r"^([ ]*)([A-Za-z0-9_.-]+):(.*)$")

for idx, line in enumerate(lines):
    lineno = idx + 1
    body, _ = split_ending(line)
    stripped = body.strip()

    if not stripped or stripped.startswith("#"):
        continue

    if stripped == "---":
        if seen_doc_start or global_count > 0 or idx > 0:
            sys.exit(f"ERROR: Multi-document YAML is not supported (line {lineno})")
        seen_doc_start = True
        continue

    if stripped == "...":
        sys.exit(f"ERROR: Multi-document YAML end marker is not supported (line {lineno})")

    leading = body[: len(body) - len(body.lstrip(space_tab))]
    if tab in leading:
        sys.exit(f"ERROR: Tab indentation is not supported in YAML (line {lineno})")
    indent = len(leading)

    if indent == 0:
        in_global = False
        current_global_key = None
        m = key_re.match(body)
        if not m:
            sys.exit(f"ERROR: Unexpected top-level YAML syntax on line {lineno}")
        top_key = m.group(2)
        rest = m.group(3).lstrip(" ")
        if top_key == "global":
            global_count += 1
            if global_count > 1:
                sys.exit(f"ERROR: Duplicate top-level 'global' key on line {lineno}")
            if rest and not rest.startswith("#"):
                sys.exit(f"ERROR: Top-level 'global' must be a mapping (line {lineno})")
            in_global = True
            global_indent = None
        continue

    if not in_global:
        continue

    if global_indent is None:
        global_indent = indent
    elif indent < global_indent:
        sys.exit(f"ERROR: Malformed indentation inside 'global' block on line {lineno}")
    elif indent > global_indent:
        if current_global_key in ("imageRegistry", "imageTag"):
            sys.exit(f"ERROR: global.{current_global_key} must be a scalar, not a nested mapping/list (line {lineno})")
        continue

    m = key_re.match(body)
    if not m:
        sys.exit(f"ERROR: Malformed mapping entry inside 'global' block on line {lineno}")
    sub_key = m.group(2)
    current_global_key = sub_key
    raw_after_colon = m.group(3)
    ws_after_colon = raw_after_colon[: len(raw_after_colon) - len(raw_after_colon.lstrip(" "))]
    raw_val = raw_after_colon[len(ws_after_colon):].rstrip(space_tab)

    if sub_key == "imageRegistry":
        val, q, tail = parse_scalar(raw_val, "imageRegistry", lineno)
        registry_matches.append((idx, lineno, val))
    elif sub_key == "imageTag":
        val, q, tail = parse_scalar(raw_val, "imageTag", lineno)
        tag_matches.append((idx, lineno, leading, ws_after_colon, val, q, tail))

if global_count != 1:
    sys.exit("ERROR: Missing top-level 'global' mapping in values-production.yaml")
if len(registry_matches) != 1:
    sys.exit(f"ERROR: Expected exactly 1 global.imageRegistry entry, found {len(registry_matches)}")
if len(tag_matches) != 1:
    sys.exit(f"ERROR: Expected exactly 1 global.imageTag entry, found {len(tag_matches)}")

actual_registry = registry_matches[0][2]
if "ACCOUNT_ID" in actual_registry or "REPLACE_WITH" in actual_registry:
    sys.exit(
        f"ERROR: global.imageRegistry is still a placeholder ('{actual_registry}'); "
        f"expected '{expected_registry}'"
    )
if actual_registry != expected_registry:
    sys.exit(
        f"ERROR: global.imageRegistry mismatch: configured '{actual_registry}', "
        f"build pushed to '{expected_registry}'"
    )

idx, lineno, leading, ws_after_colon, current_tag, quote_char, tail = tag_matches[0]
if current_tag == new_tag:
    print(f"global.imageTag is already '{new_tag}'; skipping commit and push.")
    sys.exit(0)

_, ending = split_ending(lines[idx])
out_quote = quote_char if quote_char else '"'
sep = ws_after_colon if ws_after_colon else " "
lines[idx] = f"{leading}imageTag:{sep}{out_quote}{new_tag}{out_quote}{tail}{ending}"

with open(values_path, "w", encoding="utf-8", newline="") as f:
    f.writelines(lines)

print(f"Updated global.imageTag from '{current_tag}' to '{new_tag}' in {values_path}")
EOF

                        if git -C "$GITOPS_DIR" diff --quiet -- "$GITOPS_VALUES_FILE"; then
                            echo "No changes to commit in GitOps repository."
                            exit 0
                        fi

                        git -C "$GITOPS_DIR" config user.name "shopsphere-jenkins"
                        git -C "$GITOPS_DIR" config user.email "jenkins@shopsphere.local"

                        git -C "$GITOPS_DIR" add -- "$GITOPS_VALUES_FILE"
                        git -C "$GITOPS_DIR" commit -m "chore(deploy): release ShopSphere ${IMAGE_TAG}"
                        git -C "$GITOPS_DIR" push origin "HEAD:${GITOPS_BRANCH}"
                    '''
                }
            }
        }
    }

    post {
        always {
            sh '''
                docker rm -fv \
                    "$CI_PREFIX-lint" \
                    "$CI_PREFIX-postgres" \
                    "$CI_PREFIX-redis" \
                    "$CI_PREFIX-elasticmq" \
                    "$CI_PREFIX-sqs-check" \
                    "$CI_PREFIX-tests" || true

                docker network rm "$CI_PREFIX" || true

                if COMMIT_SHA=$(git rev-parse --verify HEAD 2>/dev/null); then
                    IMAGE_TAG="$COMMIT_SHA-${BUILD_NUMBER}"

                    for service in frontend catalog order inventory notification-worker
                    do
                        if [ -n "${ECR_REGISTRY:-}" ]; then
                            docker image rm \
                                "$ECR_REGISTRY/shopsphere/$service:$IMAGE_TAG" || true
                        fi

                        docker image rm \
                            "shopsphere/$service:$IMAGE_TAG" || true
                    done
                fi

                if [ -n "${ECR_REGISTRY:-}" ]; then
                    docker logout "$ECR_REGISTRY" || true
                fi
            '''
        }

        success {
            echo 'ShopSphere CI pipeline completed successfully.'
        }

        failure {
            echo 'ShopSphere CI pipeline failed. Check the console logs.'
        }
    }
}
