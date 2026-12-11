#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
umask 077
profile=opentournament-lab3
ns=opentournament
minikube start -p "$profile" --driver=docker --cpus=4 --memory=6144
k() { kubectl --context "$profile" -n "$ns" "$@"; }
# Build with Docker directly so each Dockerfile's .dockerignore is honored.
# Transfer the archive explicitly rather than relying on the node's build context.
images_dir=$(mktemp -d)
archive="$images_dir/image.tar"
trap 'rm -f -- "$archive"; rmdir -- "$images_dir"' EXIT
for dir in lab3/docker/*; do
  [ -f "$dir/Dockerfile" ] || continue
  name=${dir##*/}
  image="opentournament/$name:lab3"
  docker build -t "$image" -f "$dir/Dockerfile" .
  docker image save --output "$archive" "$image"
  minikube -p "$profile" image load "$archive" --overwrite=true
  rm -f -- "$archive"
done
k apply -f lab3/k8s/namespace.yaml
python3 scripts/setup_local_env.py
# Supply only credential keys to the namespace. Never print their values.
awk -F= '$1 ~ /(_PASSWORD|_TOKEN)$/ {print}' .env |
  k create secret generic credentials --from-env-file=/dev/stdin --dry-run=client -o yaml |
  k apply --server-side -f -
for stage in settings postgres-scripts infrastructure; do k apply -f "lab3/k8s/$stage.yaml"; done
for name in postgres rabbitmq; do k rollout status "deployment/$name" --timeout=5m; done
for stage in provision migrations; do
  k apply -f "lab3/k8s/$stage.yaml"
  k wait --for=condition=complete -f "lab3/k8s/$stage.yaml" --timeout=5m
done
k apply -f lab3/k8s/backends.yaml
k apply -f lab3/k8s/gateway.yaml
if ! k rollout status deployment --timeout=5m; then
  k get pods -o wide || true
  k get events --sort-by=.metadata.creationTimestamp || true
  exit 1
fi
k get deployments,services,pods
