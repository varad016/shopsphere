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
    }
}