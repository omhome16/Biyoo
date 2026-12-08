FROM node:24-bookworm-slim AS build
WORKDIR /opt/biyoo
ENV NEXT_TELEMETRY_DISABLED=1
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci
COPY . .
RUN npm run build

FROM node:24-bookworm-slim AS runtime
WORKDIR /opt/biyoo
ENV NODE_ENV=production HOSTNAME=0.0.0.0 PORT=3000 NEXT_TELEMETRY_DISABLED=1
COPY --from=build --chown=node:node /opt/biyoo/.next/standalone ./
COPY --from=build --chown=node:node /opt/biyoo/.next/static ./.next/static
COPY --from=build --chown=node:node /opt/biyoo/public ./public
USER node
EXPOSE 3000
CMD ["node", "server.js"]
