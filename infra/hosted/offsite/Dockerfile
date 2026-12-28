# The tools for backups outside the server (#23): age locks and opens them, rclone moves them. The
# "alerts" container uses the same image, for curl and jq.
# Alpine's signed packages, because Ubuntu 24.04 has an age without the newer kind of key (1.3 and
# later; docs/operations/offsite-backup.md).
FROM alpine:3.24@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf
RUN apk add --no-cache "age>=1.3" "rclone>=1.75" curl jq
ENTRYPOINT ["sh", "/offsite.sh"]
