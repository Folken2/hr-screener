# Use Python 3.12 slim image for smaller size
FROM python:3.12-slim

# Set working directory
WORKDIR /app

# Build toolchain for any wheels that need compiling. Removed in the same
# layer so gcc never reaches the published image.
RUN apt-get update && apt-get install -y --no-install-recommends gcc \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first for better Docker layer caching
COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt \
    && apt-get purge -y gcc \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

# Copy application code
COPY . .

# Runtime paths the agent writes to (screenings, traces, stage tracker).
RUN mkdir -p data/screenings data/stage_tracker traces \
    && useradd --create-home --uid 10001 appuser \
    && chown -R appuser:appuser /app
USER appuser

# Expose port (Railway sets PORT at runtime)
EXPOSE 8000

CMD ["python", "run_adk.py"]
