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
