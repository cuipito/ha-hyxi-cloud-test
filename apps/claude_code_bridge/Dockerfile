# Plain Alpine: the bridge needs only Python's standard library and the
# Claude Code binary from Anthropic's signed apk repository.
FROM alpine:3.24

ARG BUILD_VERSION=dev
ARG CLAUDE_CHANNEL=stable
ARG CLAUDE_REPO_SIGNER_SHA256=395759c1f7449ef4cdef305a42e820f3c766d6090d142634ebdb049f113168b6

RUN apk add --no-cache bash ca-certificates python3 \
    && wget -q -O /etc/apk/keys/claude-code.rsa.pub \
        https://downloads.claude.ai/keys/claude-code.rsa.pub \
    && echo "${CLAUDE_REPO_SIGNER_SHA256}  /etc/apk/keys/claude-code.rsa.pub" | sha256sum -c - \
    && echo "https://downloads.claude.ai/claude-code/apk/${CLAUDE_CHANNEL}" >> /etc/apk/repositories \
    && apk add --no-cache claude-code \
    && claude --version

COPY claude_bridge.py /app/claude_bridge.py

ENV PYTHONUNBUFFERED=1 \
    DISABLE_AUTOUPDATER=1

LABEL org.opencontainers.image.title="Claude Code bridge (dev)" \
      org.opencontainers.image.version="${BUILD_VERSION}"

EXPOSE 8099
CMD ["python3", "/app/claude_bridge.py"]
