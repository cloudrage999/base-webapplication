#!/usr/bin/env bash
# Prints what the build agent can do. Run it once by hand on the Jenkins agent and send the output when asking for help.
echo "== host =="; . /etc/os-release 2>/dev/null; echo "$PRETTY_NAME  kernel $(uname -r)  arch $(uname -m)  cpus $(nproc)  mem $(free -g | awk '/Mem/{print $2" GB"}')"
echo "== disk (needs ~15 GB free for a full release) =="; df -h . /var/lib/containers 2>/dev/null | sed 's/^/  /'
for t in git python3 node npm podman buildah skopeo docker docker-compose podman-compose make curl tar gzip sha256sum; do
  if command -v $t >/dev/null 2>&1; then printf '  %-15s %s\n' "$t" "$($t --version 2>&1 | head -n1)"; else printf '  %-15s MISSING\n' "$t"; fi
done
echo "== podman =="; podman info --format '  rootless={{.Host.Security.Rootless}} graphDriver={{.Store.GraphDriver}} cgroups={{.Host.CgroupsVersion}} runRoot={{.Store.RunRoot}}' 2>&1 | head -n3
podman compose version 2>&1 | head -n2 | sed 's/^/  compose: /'
echo "== registries reachable from here =="
for u in https://registry-1.docker.io/v2/ https://docker.redpanda.com/v2/ https://quay.io/v2/ https://gcr.io/v2/ https://ghcr.io/v2/ https://pypi.org/simple/ https://registry.npmjs.org/ https://download.docker.com/linux/ubuntu/; do
  printf '  %-48s %s\n' "$u" "$(curl -s -o /dev/null -m 8 -w '%{http_code}' "$u" 2>/dev/null || echo fail)"
done
echo "== proxy / CA =="; env | grep -i -E '^(http|https|no)_proxy=' | sed 's/^/  /'; ls /etc/pki/ca-trust/source/anchors 2>/dev/null | head -5 | sed 's/^/  anchor: /'
echo "== subuid/subgid (rootless podman) =="; grep "^$(id -un):" /etc/subuid /etc/subgid 2>/dev/null | sed 's/^/  /'
