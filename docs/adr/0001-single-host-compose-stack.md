# 0001 One host, one Docker Compose stack, offline install

Status: Accepted

## Context

The products run inside organisations' internal networks, often without internet access on the server. Operators are system administrators, not Kubernetes specialists. Data volumes are small enough for one machine.

## Decision

The deployment is one Docker Compose stack on one Linux host. Releases are built on a machine with internet access and carried to the server as one package that holds every image and file (`make-release.sh`). The same import command installs and updates. A native (no Docker) install exists as a secondary route.

## Consequences

- Simple to operate, back up and reason about.
- No horizontal scaling across hosts; capacity grows with the host (more slots).
- The hot standby runs on the same host, so it protects against a failed volume, not a failed machine. Off-server backups cover that case.
