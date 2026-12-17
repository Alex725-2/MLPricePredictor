FROM node:24-bookworm-slim AS build
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY requirements-lock.txt /src/
COPY docs/ /src/docs/
COPY backend/MLPricePredictor.Api/*.csproj /src/backend/MLPricePredictor.Api/
COPY tests/MLPricePredictor.Api.Tests/*.csproj /src/tests/MLPricePredictor.Api.Tests/
COPY frontend/ ./
RUN npm run build

FROM nginx:stable-alpine
RUN apk --no-cache upgrade
COPY deploy/nginx.conf /etc/nginx/nginx.conf
COPY --from=build /src/frontend/dist/ /srv/frontend/
USER nginx
EXPOSE 8080
STOPSIGNAL SIGQUIT
HEALTHCHECK --interval=15s --timeout=8s --start-period=10s --retries=4 \
  CMD wget -q -T 3 -O /dev/null http://127.0.0.1:8080/ && wget -q -T 3 -O /dev/null http://127.0.0.1:8080/ready
ENTRYPOINT ["nginx","-g","daemon off;"]
