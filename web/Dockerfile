# Build the single-page app, then serve the static files with nginx.
FROM node:26.13.1-alpine AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# Vite bakes these into the bundle at build time (they are public, not secrets).
ARG VITE_API_URL=http://localhost:8000
ARG VITE_OIDC_AUTHORITY=http://localhost:8080/realms/bella
ARG VITE_OIDC_CLIENT_ID=bella-web
ARG VITE_PLATFORM_ADMIN_ROLE=bella-admin
RUN npm run build

FROM nginx:1.30.8-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY --from=build /web/dist /usr/share/nginx/html
EXPOSE 80
