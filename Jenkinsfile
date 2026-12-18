// Jenkins pipeline: pick the branch in Jenkins (Git/GitLab plugin), press Build -> ONE file comes out:
//     build/appbase-release_<version>.tar.gz   (+ .sha256)
// Build agent: a RHEL-family Linux (e.g. Oracle Linux, Rocky) with Podman (a temporary `docker` shim is used by make-release.sh; nothing is installed system-wide).
// Server side: tar xzf ... && cd appbase-release_<version> && ./install.sh --dir /opt/appbase --host <ip>
//   -> raw Ubuntu 24.04 / Docker only / existing installation are detected and handled by install.sh (see make-release.sh).
pipeline {
  agent { label params.AGENT_LABEL ?: '' }
  options { timestamps(); disableConcurrentBuilds(); timeout(time: 90, unit: 'MINUTES'); buildDiscarder(logRotator(numToKeepStr: '10', artifactNumToKeepStr: '5')) }
  parameters {
    string(name: 'AGENT_LABEL', defaultValue: '', description: 'Jenkins agent label (empty = any)')
    choice(name: 'PACKAGE', choices: ['full', 'lite'], description: 'full = all images + Docker packages (works for every server scenario); lite = application images only (updates of servers that already have Docker)')
    choice(name: 'PREREQS_SOURCE', choices: ['docker', 'ubuntu'], description: 'Where the Docker packages for the Ubuntu 24.04 servers come from (ubuntu = Ubuntu docker.io, if download.docker.com is blocked)')
    booleanParam(name: 'RUN_TESTS', defaultValue: true, description: 'Backend tests, lint, frontend type-check before packaging')
    string(name: 'VERSION', defaultValue: '', description: 'Optional release name (letters, digits, . _ -). Empty = date-branch-commit-build')
  }
  environment {
    CI = 'true'
    PIP_EXTRA_ARGS = "${env.PIP_EXTRA_ARGS ?: ''}"
  }
  stages {
    stage('Environment') {
      steps { sh 'chmod +x ci/*.sh *.sh docker/*.sh && ci/env-report.sh' }
    }
    stage('Tests') {
      when { expression { params.RUN_TESTS } }
      parallel {
        stage('Backend') { steps { sh 'ci/test-backend.sh' } }
        stage('Frontend') { steps { sh 'ci/test-frontend.sh' } }
        stage('Shell suites') { steps { sh 'for t in tests/test_*.sh; do bash "$t"; done' } }
      }
    }
    stage('Build release') {
      steps {
        sh '''
          ARGS=""
          [ "$PACKAGE" = lite ] && ARGS="$ARGS --lite"
          [ "$PACKAGE" = full ] && ARGS="$ARGS --prereqs-source $PREREQS_SOURCE"
          [ -n "$VERSION" ] && ARGS="$ARGS --version $VERSION"
          ./make-release.sh $ARGS
        '''
      }
    }
    stage('Verify package') {
      steps { sh 'ci/verify-release.sh build/appbase-release_*.tar.gz' }
    }
  }
  post {
    success { archiveArtifacts artifacts: 'build/appbase-release_*.tar.gz, build/appbase-release_*.tar.gz.sha256', fingerprint: true }
    always  { sh 'rm -rf build/.release.* || true' }
  }
}
