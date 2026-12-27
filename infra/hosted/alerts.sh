#!/bin/sh
# Runs all day in the "alerts" container (#23). Every ALERT_EVERY seconds it asks Prometheus which
# rules of docs/operations/alerts.yml fire and reports "fine" or "failed" to a check at
# Healthchecks.io, which writes the e-mail. When this stops, or the server does, the missing report
# raises the alarm. Steps: docs/operations/hosting.md, "Messages when something is wrong"
set -eu
set -o pipefail

problems() { # one line for each; nothing when all is well
  # A restart of Prometheus is no problem, so it gets a minute to answer.
  curl -fsS -m 10 --retry 6 --retry-delay 10 --retry-all-errors \
    'http://prometheus:9090/api/v1/rules?type=alert' |
    jq -r '[.data.groups[].rules[]] |
      if length == 0 then "Prometheus has no alert rules"
      else .[] |
        if .health == "err" then "\(.name): the rule cannot be evaluated"
        elif .state == "firing" then "\(.name): \(.annotations.summary)"
        else empty end
      end'
}
report() { # report [fail <text>]
  [ "$ALERT_PING_URL" = none ] ||
    curl -fsS -m 10 --retry 3 -o /dev/null ${2:+--data-raw "$2"} "$ALERT_PING_URL${1:+/$1}" ||
    echo "the report did not go out" >&2
}

before=unknown
while :; do
  now=$(problems) || now="Prometheus does not answer"
  # The log gets the changes only.
  [ "$now" = "$before" ] || echo "${now:-no alert fires}"
  before=$now
  if [ -n "$now" ]; then report fail "$now"; else report; fi
  sleep "$ALERT_EVERY"
done
