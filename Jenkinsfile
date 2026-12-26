pipeline {
    agent any

    options {
        skipDefaultCheckout()
        disableConcurrentBuilds()
    }

    environment {
    CI_PREFIX = "shopsphere-ci-${env.BUILD_NUMBER}"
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
                softwaremill/elasticmq-native:latest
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
    }

    post {
    always {
        sh '''
            docker rm -fv \
                "$CI_PREFIX-postgres" \
                "$CI_PREFIX-redis" \
                "$CI_PREFIX-elasticmq" || true

            docker network rm "$CI_PREFIX" || true
        '''
    }
}
}