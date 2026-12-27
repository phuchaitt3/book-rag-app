# The tools for backups outside the server (#23): age locks and opens them, rclone moves them.
# Alpine's signed packages, because Ubuntu 24.04 has an age without the newer kind of key (1.3 and
# later; docs/operations/hosting.md, "Backups outside the server").
FROM alpine:3.24@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf
RUN apk add --no-cache "age>=1.3" "rclone>=1.75" curl
ENTRYPOINT ["sh", "/offsite.sh"]
