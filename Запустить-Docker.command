#!/bin/bash
set -euo pipefail

cd -P -- "$(dirname -- "$0")"
root=$PWD
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/.docker/bin"

fail() {
    printf '%s\n' "$@" >&2
    exit 1
}

if [[ $(git branch --show-current) != develop ]]; then
    fail 'Откройте Запустить-Docker.command из клона «Северный Альянс» на ветке develop.'
fi
if ! command -v docker >/dev/null || ! docker compose version >/dev/null; then
    fail 'Для запуска установите Docker Desktop с Docker Compose.'
fi

docker_endpoint=${DOCKER_HOST:-}
if [[ -n ${DOCKER_CONTEXT:-} || -z $docker_endpoint ]]; then
    docker_endpoint=$(docker context inspect --format '{{.Endpoints.docker.Host}}')
fi
if [[ $docker_endpoint != unix://* ]]; then
    fail 'Выберите локальный контекст Docker Desktop и запустите файл ещё раз.'
fi
if ! docker_error=$(docker info --format '{{.ServerVersion}}' 2>&1); then
    fail 'Не удалось подключиться к Docker. Откройте Docker Desktop, дождитесь запуска и повторите.' "$docker_error"
fi

project_directories() {
    docker ps -a --filter "label=com.docker.compose.project=$1" \
        --format '{{.Label "com.docker.compose.project"}} {{.Label "com.docker.compose.project.working_dir"}}' | sort -u
}

project=arcticflow-develop
develop_directories=$(project_directories "$project")
if [[ -n $develop_directories && $develop_directories != "$project $root" ]]; then
    fail "Проект Docker $project уже используется из другой папки." "$develop_directories"
fi
volume=$(docker volume ls --filter "name=^${project}_pgdata$" --format '{{.Name}}')
if [[ -z $develop_directories ]]; then
    existing_directories=$(project_directories arcticflow)
    if [[ -z $volume && $existing_directories == "arcticflow $root" ]]; then
        project=arcticflow
        volume=$(docker volume ls --filter "name=^${project}_pgdata$" --format '{{.Name}}')
    fi
fi
if [[ -n $volume ]]; then
    volume_owner=$(docker volume inspect "$volume" \
        --format '{{index .Labels "com.docker.compose.project"}} {{index .Labels "com.docker.compose.volume"}}')
    if [[ $volume_owner != "$project pgdata" ]]; then
        fail "Том $volume имеет другие метки Docker Compose. Проверьте владельца тома перед запуском."
    fi
fi

export COMPOSE_PROJECT_NAME=$project
export COMPOSE_FILE="$root/compose.yaml"
export ARCTICFLOW_PORT=8080
url=http://127.0.0.1:8080

binding=$(docker ps --format '{{.ID}}\t{{.Label "com.docker.compose.project"}}\t{{.Label "com.docker.compose.service"}}\t{{.Ports}}' |
    awk -F '\t' '$4 ~ /(^|, )(127[.]0[.]0[.]1|0[.]0[.]0[.]0):8080->[0-9]+\/tcp(,|$)/ { print }')
old_frontend=
if [[ -n $binding ]]; then
    if [[ $binding == *$'\n'* ]]; then
        fail 'Несколько контейнеров публикуют порт 8080. Проверьте вывод docker ps.' "$binding"
    fi
    IFS=$'\t' read -r container_id port_project port_service _ <<< "$binding"
    if [[ $port_project != "$project" || $port_service != frontend ]]; then
        if [[ $port_project != arcticflow && $port_project != arcticflow-* ]] || [[ $port_service != frontend ]]; then
            fail "Порт 8080 занят контейнером $container_id. Освободите порт и повторите запуск."
        fi
        openapi=$(curl --noproxy '*' --max-time 5 -fsS "$url/api/openapi.json") ||
            fail "Порт 8080 занят контейнером $container_id. Не удалось подтвердить, что он обслуживает «Северный Альянс»."
        if ! grep -Eq '"title"[[:space:]]*:[[:space:]]*"(ArcticFlow|Северный Альянс)"' <<< "$openapi" ||
            ! grep -Fq '"/api/v1/scenarios"' <<< "$openapi"; then
            fail "Порт 8080 занят контейнером $container_id с другим API. Освободите порт и повторите запуск."
        fi
        old_frontend=$container_id
    fi
elif listener=$(lsof -nP -iTCP:8080 -sTCP:LISTEN); then
    fail 'Порт 8080 занят локальным процессом. Остановите процесс из его окна терминала и повторите запуск.' "$listener"
fi

printf 'Сборка «Северного Альянса» из develop в проекте %s\n' "$project"
docker compose build
if [[ -n $old_frontend ]]; then
    printf 'Освобождаю порт 8080 от предыдущей сборки «Северного Альянса» в проекте %s\n' "$port_project"
    docker stop "$old_frontend" >/dev/null
fi

if ! docker compose up --force-recreate --wait || ! ./scripts/smoke.sh; then
    if [[ -n $old_frontend ]]; then
        if docker compose stop frontend && docker start "$old_frontend" >/dev/null; then
            printf 'Предыдущая сборка снова запущена на порту 8080.\n' >&2
        fi
    fi
    fail "Проверка «Северного Альянса» в проекте $project завершилась ошибкой. Выполните docker compose -p $project logs db migrate backend frontend из этой папки."
fi

printf 'Северный Альянс готов — %s/\n' "$url"
open "$url/"
