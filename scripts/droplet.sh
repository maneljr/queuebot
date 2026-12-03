#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
deploy_config="${QUEUEBOT_DEPLOY_CONFIG:-/etc/queuebot/deploy.env}"

usage() {
  echo "Uso: bash scripts/droplet.sh {check|build|web|start-worker|stop-worker|update|status|logs}"
}

case "${1:-}" in
  check|build|web|start-worker|stop-worker|update|status|logs) action="$1" ;;
  *) usage; exit 2 ;;
esac

if [[ ! -r "$deploy_config" ]]; then
  echo "Arquivo de deploy indisponivel: $deploy_config" >&2
  echo "Prepare-o a partir de deploy/droplet.env.example. Segredos ficam em runtime.env, fora do Git." >&2
  exit 1
fi

compose() {
  docker compose --project-directory "$project_dir" --env-file "$deploy_config" \
    -f "$project_dir/compose.yaml" "$@"
}

# Validation never prints the resolved environment, which contains secrets.
compose --profile telegram config --quiet

case "$action" in
  check)
    docker info >/dev/null
    compose run --rm --no-deps web python -m cloud.manage check
    echo "Configuracao e banco acessiveis. Um heartbeat pode pertencer ao worker antigo."
    ;;
  build)
    compose --profile telegram build --pull web worker
    compose pull proxy
    ;;
  web)
    compose up -d --no-build web proxy
    echo "HTTP iniciado. Nenhum worker foi iniciado por este comando."
    ;;
  start-worker)
    echo "Iniciando worker. O antigo deve estar encerrado; o lock do banco impede concorrencia."
    compose --profile telegram up -d --no-deps --no-build worker
    ;;
  stop-worker)
    compose --profile telegram stop worker
    ;;
  update)
    running="$(compose --profile telegram ps --status running --services)"
    worker_was_running=false
    while IFS= read -r service; do
      if [[ "$service" == worker ]]; then worker_was_running=true; fi
    done <<< "$running"
    # A failed build leaves the running application untouched.
    compose --profile telegram build --pull web worker
    compose pull proxy
    if "$worker_was_running"; then compose --profile telegram stop worker; fi
    compose up -d --no-build web proxy
    if "$worker_was_running"; then
      compose --profile telegram up -d --no-deps --no-build worker
    else
      echo "Worker permaneceu parado. Use start-worker quando o corte estiver confirmado."
    fi
    ;;
  status)
    compose --profile telegram ps --all
    ;;
  logs)
    compose --profile telegram logs --tail 100 web worker proxy
    ;;
esac
