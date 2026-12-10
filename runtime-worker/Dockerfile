FROM pytorch/pytorch:2.10.0-cuda12.8-cudnn9-runtime@sha256:b85566342b86d13a67712e9315d40cdc2dad7f8d86df1aff3831f80835edbcca

ARG MODELFORGE_VERSION=0.0.0
ARG MODELFORGE_COMMIT=""
ARG MODELFORGE_BUILT_AT=""
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MODELFORGE_BUILD_COMMIT=${MODELFORGE_COMMIT} \
    MODELFORGE_BUILD_TIMESTAMP=${MODELFORGE_BUILT_AT} \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    HF_DATASETS_OFFLINE=1 \
    TOKENIZERS_PARALLELISM=false \
    HF_HOME=/tmp/huggingface

LABEL org.opencontainers.image.title="ITWorx ModelForge runtime worker"
LABEL org.opencontainers.image.description="Private typed model runtime for ITWorx ModelForge"
LABEL org.opencontainers.image.version="${MODELFORGE_VERSION}"
LABEL org.opencontainers.image.revision="${MODELFORGE_COMMIT}"
LABEL org.opencontainers.image.created="${MODELFORGE_BUILT_AT}"
LABEL org.opencontainers.image.source="https://git.example.com/example/modelforge"
LABEL org.opencontainers.image.vendor="ITWorx"
LABEL org.opencontainers.image.licenses="AGPL-3.0-or-later"

WORKDIR /build
COPY config/security/build-toolchain.lock /tmp/modelforge-build-toolchain.lock
COPY runtime-worker ./runtime-worker
# The upstream image installs its CUDA Python wheels in /usr/local and also carries Ubuntu's
# packaging tools in /usr. Remove the latter with dpkg before updating upstream's wheels with pip.
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade --yes \
    && DEBIAN_FRONTEND=noninteractive apt-get purge --yes linux-libc-dev python3-pip python3-wheel python3-setuptools \
    && rm -rf /var/lib/apt/lists/*
# spin is an upstream scientific-package development CLI with its own click constraint.
RUN export PIP_BREAK_SYSTEM_PACKAGES=1 \
    && python -m pip uninstall --yes spin uv \
    && python -m pip install --no-cache-dir --require-hashes --only-binary=:all: \
        --index-url https://pypi.org/simple -r /tmp/modelforge-build-toolchain.lock \
    && python -m pip install --no-cache-dir --no-build-isolation './runtime-worker[inference]' \
    && pip check \
    && python -m pip uninstall --yes pip setuptools wheel editables hatchling pathspec pluggy \
        tomlkit trove-classifiers \
    # This is the only shared group: it grants the worker read-only access to the Node Agent's
    # 0640 node credential in the project-scoped, read-only state volume.
    && groupadd --system --gid 101 modelforge-agent \
    && groupadd --system modelforge-runtime \
    && useradd --system --gid modelforge-runtime --groups modelforge-agent --home /app modelforge-runtime \
    && mkdir -p /app /tmp/huggingface \
    && chown -R modelforge-runtime:modelforge-runtime /app /tmp/huggingface

USER modelforge-runtime
WORKDIR /app
RUN python -c "import os, torch, sentence_transformers, modelforge_runtime_worker.main; assert os.getuid() != 0 and os.getgid() != 101 and 101 in os.getgroups(); assert torch.version.cuda == '12.8'"
CMD ["modelforge-runtime-worker"]
