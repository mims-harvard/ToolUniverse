FROM python:3.12-slim

WORKDIR /app

# Runtime libraries for packages that need them
RUN apt-get update && apt-get install -y --no-install-recommends \
  libxrender1 \
  libxext6 \
  libsm6 \
  libx11-6 \
  libexpat1 \
  && rm -rf /var/lib/apt/lists/*

# Install tooluniverse from PyPI. The compilers are only needed while pip runs,
# for a dependency without a ready-made wheel. They are installed and removed in
# this same step: removed in a later step, they would still be in the image.
RUN apt-get update && apt-get install -y --no-install-recommends gcc g++ \
  && pip install --no-cache-dir tooluniverse \
  && apt-get purge -y gcc g++ \
  && apt-get autoremove -y --purge \
  && rm -rf /var/lib/apt/lists/*

# Set environment variable to reduce verbosity (optional)
ENV TOOLUNIVERSE_LOG_LEVEL=WARNING

# Run the MCP server with stdio transport
# TOOLUNIVERSE_STDIO_MODE=1 is automatically set by tooluniverse-smcp-stdio
CMD ["tooluniverse-smcp-stdio"]

