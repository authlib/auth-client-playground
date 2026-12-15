#!/usr/bin/env bash
# Run OpenID Foundation RP plans against the playground.
# Usage: conformance/run.sh [--keep] [--remote] [--plan <id>] [plan|module...]
# Without a plan, it runs them all. --keep leaves the containers running, to
# read the logs at https://localhost.emobix.co.uk:8443. --remote uses a remote
# suite instead of the containers. --plan runs modules again in an existing
# plan: the modules given, or the ones whose result is not the expected one.
set -euo pipefail

cd "$(dirname "$0")"

PLANS=(config basic basic-dynamic formpost-basic dynamic refresh-token)
USAGE="Usage: conformance/run.sh [--keep] [--remote] [--plan <id>] [plan|module...]
Plans: ${PLANS[*]}"
SUITE_URL=https://localhost.emobix.co.uk:8443/
STOP_COMMAND="docker compose -f conformance/compose.yaml down --volumes"

keep=false
remote=false
plan_id=
names=()
while [ $# -gt 0 ]; do
    case $1 in
        --keep) keep=true ;;
        --remote) remote=true ;;
        --plan)
            if [ $# -lt 2 ]; then
                echo "$USAGE" >&2
                exit 2
            fi
            plan_id=$2
            shift
            ;;
        -*)
            echo "$USAGE" >&2
            exit 2
            ;;
        *) names+=("$1") ;;
    esac
    shift
done

# Without --plan, the names are plans. With it, they are modules of the plan.
if [ -z "$plan_id" ]; then
    for name in "${names[@]}"; do
        if [[ ! " ${PLANS[*]} " == *" $name "* ]]; then
            echo "$USAGE" >&2
            exit 2
        fi
    done
    if [ ${#names[@]} -eq 0 ]; then
        names=("${PLANS[@]}")
    fi
fi
if [ "$keep" = true ] && [ -n "$plan_id" ]; then
    echo "--keep has no effect with --plan: the containers stay." >&2
    exit 2
fi
driver_arguments=()
if [ -n "$plan_id" ]; then
    driver_arguments+=(--plan "$plan_id")
fi
driver_arguments+=("${names[@]}")

if [ "$remote" = true ]; then
    if [ "$keep" = true ]; then
        echo "--keep has no effect with --remote." >&2
        exit 2
    fi
    : "${CONFORMANCE_TOKEN:?Set CONFORMANCE_TOKEN to a token of the suite.}"
    : "${CONFORMANCE_TARGET:?Set CONFORMANCE_TARGET to the URL of the playground.}"
    export CONFORMANCE_SERVER=${CONFORMANCE_SERVER:-https://www.certification.openid.net/}
    if [ -z "$plan_id" ]; then
        rm -rf results
    fi
    exec uv run --only-group conformance python driver.py "${driver_arguments[@]}"
fi

# The driver writes the results as the user of the host.
export HOST_UID HOST_GID
HOST_UID=$(id -u)
HOST_GID=$(id -g)

# A plan kept with --keep is resumed in the same containers.
if [ -n "$plan_id" ]; then
    if [ -z "$(docker compose ps --quiet nginx)" ]; then
        echo "No conformance stack runs. Start one with conformance/run.sh --keep." >&2
        exit 1
    fi
    exec docker compose run --rm driver "${driver_arguments[@]}"
fi

# A second run would reuse the containers of the first one, then remove them.
if [ -n "$(docker compose ps --all --quiet)" ]; then
    echo "A conformance stack already exists. Stop it with:" >&2
    echo "$STOP_COMMAND" >&2
    exit 1
fi

# The suite nginx certificate has no SAN, so the playground would refuse it.
# Each run makes a new certificate. The playground and the driver trust it.
mkdir -p tls
if ! output=$(openssl req -x509 -newkey rsa:2048 -nodes -days 30 \
    -subj "/CN=localhost.emobix.co.uk" \
    -addext "subjectAltName=DNS:localhost.emobix.co.uk" \
    -keyout tls/suite.key -out tls/suite.crt 2>&1); then
    printf '%s\n' "$output" >&2
    exit 1
fi
# The nginx user of the suite image reads the key.
chmod 644 tls/suite.key

rm -rf results
mkdir results

stop() {
    local status=$?
    trap - EXIT INT TERM
    if [ "$status" -ne 0 ]; then
        docker compose logs --no-color app server nginx > results/compose.log 2>&1 || true
        echo "The container logs are in conformance/results/compose.log." >&2
    fi
    if [ "$keep" = true ]; then
        echo "The containers are still running. Stop them with:"
        echo "$STOP_COMMAND"
    else
        docker compose down --volumes
    fi
    exit "$status"
}

trap stop EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

docker compose up --build --detach --wait

echo "Waiting for the suite..."
tries=0
until curl --fail --silent --cacert tls/suite.crt --max-time 5 --output /dev/null "$SUITE_URL"; do
    tries=$((tries + 1))
    if [ "$tries" -ge 90 ]; then
        echo "The suite did not start." >&2
        exit 1
    fi
    sleep 2
done

docker compose run --rm driver "${driver_arguments[@]}"
