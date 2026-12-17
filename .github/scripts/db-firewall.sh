#!/usr/bin/env bash
# Let this runner through the PostgreSQL firewall for the length of a job.
#
#   db-firewall.sh open    add a rule for this runner's public IP (unless it already gets in)
#   db-firewall.sh close   remove the rule `open` added
#
# The server only admits Azure IPs (AllowAllAzureServices) and a saved client IP, but
# GitHub also runs ubuntu-latest jobs on AWS: those time out on every connection. Each job
# opens its own rule, named gh-<epoch>-<run>-<attempt>-<random>, and closes it at the end.
# Rules left by cancelled jobs are swept by the next `open` once they are 6 hours old.
set -euo pipefail

host=$(python3 -c 'import os, urllib.parse; print(urllib.parse.urlsplit(os.environ.get("GRIDCAST_DATABASE_URL", "")).hostname or "")')
if [ -z "${AZURE_CLIENT_ID:-}" ] || [[ "$host" != *.postgres.database.azure.com ]]; then
  echo "No Azure PostgreSQL server in GRIDCAST_DATABASE_URL: firewall left alone."
  exit 0
fi
server=${host%%.*}

case "${1:-}" in
  open)
    if timeout 5 bash -c "exec 3<>/dev/tcp/$host/5432" 2>/dev/null; then
      echo "$host:5432 already reachable from this runner: no rule needed."
      exit 0
    fi
    group=$(az resource list --name "$server" \
      --resource-type Microsoft.DBforPostgreSQL/flexibleServers --query '[0].resourceGroup' -o tsv)
    ip=$(curl -fsS --retry 3 https://api.ipify.org)
    now=$(date +%s)
    rule="gh-$now-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT-$(openssl rand -hex 3)"

    for old in $(az postgres flexible-server firewall-rule list -g "$group" --server-name "$server" \
        --query "[?starts_with(name, 'gh-')].name" -o tsv); do
      created=$(echo "$old" | cut -d- -f2)
      if [[ "$created" =~ ^[0-9]+$ ]] && [ $((now - created)) -gt 21600 ]; then
        echo "Removing stale rule $old"
        az postgres flexible-server firewall-rule delete -g "$group" --server-name "$server" \
          --rule-name "$old" --yes --only-show-errors || true
      fi
    done

    echo "Opening $server to $ip as $rule"
    az postgres flexible-server firewall-rule create -g "$group" --server-name "$server" --rule-name "$rule" \
      --start-ip-address "$ip" --end-ip-address "$ip" --only-show-errors -o none
    {
      echo "GRIDCAST_FIREWALL_GROUP=$group"
      echo "GRIDCAST_FIREWALL_RULE=$rule"
    } >> "$GITHUB_ENV"
    ;;
  close)
    if [ -z "${GRIDCAST_FIREWALL_RULE:-}" ]; then
      echo "This job opened no firewall rule."
      exit 0
    fi
    echo "Closing $server rule $GRIDCAST_FIREWALL_RULE"
    az postgres flexible-server firewall-rule delete -g "$GRIDCAST_FIREWALL_GROUP" --server-name "$server" \
      --rule-name "$GRIDCAST_FIREWALL_RULE" --yes --only-show-errors
    ;;
  *)
    echo "usage: $0 open|close" >&2
    exit 2
    ;;
esac
