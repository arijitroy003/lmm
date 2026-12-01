FROM rocker/r-ver:4.6.1@sha256:bafb3b9a72791eeeb810f0bc0472e74c7f4939b20b46c96cb7ebc6838b6a25ef
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 R_HOME=/usr/local/lib/R
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv python3-dev build-essential cmake libcurl4-openssl-dev libssl-dev libxml2-dev libfontconfig1-dev libharfbuzz-dev libfribidi-dev libfreetype6-dev libpng-dev libtiff-dev libjpeg-dev libgsl-dev libnlopt-dev libuv1-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY r/install.R r/install.R
RUN mkdir -p /root/.R && echo "MAKEFLAGS = -j2" > /root/.R/Makevars
RUN Rscript r/install.R
COPY r/install_diagnostics.R r/install_diagnostics.R
RUN Rscript r/install_diagnostics.R
RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}"
COPY pyproject.toml ./
COPY pipeline ./pipeline
RUN pip install --no-cache-dir .
COPY app.py ./
COPY r ./r
COPY db ./db
COPY tests ./tests
COPY scripts ./scripts
COPY examples ./examples
COPY .streamlit ./.streamlit
RUN useradd -m -u 1000 user && mkdir -p /data && chown user:user /data /app
ENV DATA_STORE=/data STREAMLIT_SERVER_HEADLESS=true STREAMLIT_BROWSER_GATHER_USAGE_STATS=false STREAMLIT_SERVER_ENABLE_CORS=false STREAMLIT_SERVER_ENABLE_XSRF_PROTECTION=false
USER user
EXPOSE 7860
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:7860/_stcore/health')"
CMD ["streamlit", "run", "app.py", "--server.address=0.0.0.0", "--server.port=7860"]
