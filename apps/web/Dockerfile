# Build context: the repository root (the pnpm workspace lives there).
# Targets: `hosted` is the production server (compose.hosted.yaml), `build` also runs the sign-in
# migration there, and `dev`, the last and so the default, is the development server.
# trixie named on purpose: node:24-slim is still bookworm, whose zlib has CVE-2023-45853 and will get no fix (#346).
FROM node:24-trixie-slim AS source
RUN npm install -g pnpm@12.16.1
WORKDIR /app

# Dependencies first, so source edits don't invalidate this layer.
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY apps/web/package.json apps/web/
RUN pnpm install --frozen-lockfile

COPY apps/web apps/web
WORKDIR /app/apps/web

FROM source AS build
# Written into the browser's code at build time. A path, not an address, so the image fits any domain.
ARG NEXT_PUBLIC_API_URL
RUN NEXT_STANDALONE=1 NEXT_TELEMETRY_DISABLED=1 pnpm build

# Only the server and the packages it uses, without pnpm, the sources or the build tools.
FROM node:24-trixie-slim AS hosted
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=3000
COPY --from=build --chown=node:node /app/apps/web/.next/standalone ./
COPY --from=build --chown=node:node /app/apps/web/.next/static apps/web/.next/static
USER node
EXPOSE 3000
CMD ["node", "apps/web/server.js"]

FROM source AS dev
EXPOSE 3000
CMD ["pnpm", "dev", "--hostname", "0.0.0.0"]
