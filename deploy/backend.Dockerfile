FROM mcr.microsoft.com/dotnet/sdk:8.0-bookworm-slim AS build
WORKDIR /src
COPY backend/MLPricePredictor.Api/*.csproj MLPricePredictor.Api/
COPY backend/MLPricePredictor.Application/*.csproj MLPricePredictor.Application/
COPY backend/MLPricePredictor.Infrastructure/*.csproj MLPricePredictor.Infrastructure/
RUN dotnet restore MLPricePredictor.Api/MLPricePredictor.Api.csproj
COPY backend/ ./
RUN dotnet publish MLPricePredictor.Api/MLPricePredictor.Api.csproj -c Release --no-restore -o /publish -p:UseAppHost=false

FROM mcr.microsoft.com/dotnet/aspnet:8.0-bookworm-slim
RUN apt-get update --error-on=any \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=build /publish/ ./
ENV ASPNETCORE_ENVIRONMENT=Production ASPNETCORE_HTTP_PORTS=8080
USER app
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=6s --start-period=30s --retries=4 \
  CMD curl -fsS --max-time 4 http://127.0.0.1:8080/health && curl -fsS --max-time 4 http://127.0.0.1:8080/ready
ENTRYPOINT ["dotnet","MLPricePredictor.Api.dll"]
