FROM node:20-bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    bash \
    git \
    python3 \
    python3-venv \
    python3-pip \
    curl \
    jq \
    ripgrep \
    fd-find \
    && rm -rf /var/lib/apt/lists/*

RUN npm install -g @mariozechner/pi-coding-agent@0.62.0

RUN useradd -m -s /bin/bash agent
USER agent
WORKDIR /home/agent

RUN mkdir -p /home/agent/.summary-probe/bin \
             /home/agent/.summary-probe/extensions \
             /home/agent/.summary-probe/runs \
             /home/agent/.pi/agent/sessions \
             /home/agent/.pi/agent

RUN python3 -m venv /home/agent/.summary-probe/.venv \
    && /home/agent/.summary-probe/.venv/bin/pip install --no-cache-dir openai

COPY --chown=agent:agent bin/ /home/agent/.summary-probe/bin/
COPY --chown=agent:agent extensions/ /home/agent/.summary-probe/extensions/
COPY --chown=agent:agent requirements.txt /home/agent/.summary-probe/requirements.txt

# If your file is called model.json locally, copy it to the name pi expects:
COPY --chown=agent:agent models.json /home/agent/.pi/agent/models.json

ENV PATH="/home/agent/.summary-probe/.venv/bin:/home/agent/.summary-probe/bin:${PATH}"
ENV SUMMARY_PROBE_HOME="/home/agent/.summary-probe"
ENV PI_BIN="pi"
ENV PI_CODING_AGENT_DIR="/home/agent/.pi/agent"

WORKDIR /workspace

ENTRYPOINT ["/bin/bash"]