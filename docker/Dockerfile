# FinGuard AI application image: the React workspace and the Python API that serves it.
# Build from the repository root: docker build -f docker/Dockerfile .
# Status: written for the Azure profiles (configs/azure-core.yaml and configs/azure.yaml).
# Nothing here has been deployed to any subscription.

# Stage 1: build the case workspace UI.
FROM node:22-slim AS ui
WORKDIR /ui
COPY ui/package.json ui/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY ui/ ./
RUN npm run build

# Stage 2: the API, installed with the azure extra, plus only what the Azure profile reads.
FROM python:3.11-slim AS app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# No lock file is committed, so dependencies resolve from the version ranges in pyproject.toml.
# The source is only needed to build the wheel and is removed afterwards.
COPY pyproject.toml README.md ./
COPY src/ src/
RUN pip install ".[azure]" \
    && rm -rf src pyproject.toml README.md

# Files the service reads at run time, all relative to /app:
#   configs/azure-core.yaml      the phase 1 profile: Azure platform services, local data plane
#   configs/azure.yaml           the full Azure profile (phase 2 and later)
#   configs/thresholds.yaml      only for `finguard eval run`
#   playbooks/money-mule.yaml    the sealed playbook named by the profiles
#   packs/policy/neutral         the policy packs named by the profiles; also what
#                                `finguard azure index-policy` publishes to Azure AI Search
#   ui/dist                      the built UI, found through FINGUARD_UI_DIST
COPY configs/azure.yaml configs/azure-core.yaml configs/thresholds.yaml configs/
COPY playbooks/money-mule.yaml playbooks/
COPY packs/policy/neutral packs/policy/neutral
COPY --from=ui /ui/dist ui/dist

# The phase 1 profile reads a synthetic dataset and the risk model from the container, so the
# build generates them with the fixed seeds the repository uses everywhere. The data is synthetic
# by construction and carries a manifest that says so, which the data guard checks at startup.
# The full Azure profile reads the lakehouse and the model endpoint instead and does not need
# them: build with --build-arg BAKE_SYNTHETIC_DATA=false for an image without them.
ARG BAKE_SYNTHETIC_DATA=true
RUN if [ "$BAKE_SYNTHETIC_DATA" = "true" ]; then \
      python -m finguard.cli generate --scenario standard --out data/synthetic/standard \
      && python -m finguard.cli train-model --data data/synthetic/standard --out data/models/mule_risk; \
    fi

ENV FINGUARD_UI_DIST=/app/ui/dist \
    FINGUARD_PROFILE=configs/azure-core.yaml

RUN groupadd --system --gid 10001 finguard \
    && useradd --system --uid 10001 --gid finguard --create-home --shell /usr/sbin/nologin finguard
USER 10001:10001

EXPOSE 8000

# Container Apps ignores this instruction and uses the probes in infra/modules/container-app.bicep.
# It is for docker run. /health answers without a token and, outside the dev environment, says
# only that the process is up.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"]

# The container app sets FINGUARD_PROFILE to choose the profile; the image default is phase 1.
ENTRYPOINT ["python", "-m", "finguard.cli", "serve", "--host", "0.0.0.0", "--port", "8000"]
