# Clipper with everything it needs. Runs on any container host; see deploy/README.md.
FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates python3-pip ffmpeg libegl1 libgles2 libgl1 && rm -rf /var/lib/apt/lists/*
ENV UV_PYTHON_INSTALL_DIR=/opt/python PATH=/opt/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN pip3 install --no-cache-dir --break-system-packages uv && uv python install 3.13 && uv venv --seed --python 3.13 /opt/venv
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 CLIPPER_CLOUD=1 CLIPPER_HOME=/data CLIPPER_MODELS=/models OMP_NUM_THREADS=4
COPY deploy/requirements.lock deploy/requirements.lock
RUN uv pip install --no-cache --python /opt/venv/bin/python -r deploy/requirements.lock
# the speech and face models are part of the image, so a restart does not download them again
COPY clipper/__init__.py clipper/config.py clipper/models.py clipper/
RUN python -c "from clipper import models; [models.path(n) for n in models.SOURCES]"
COPY assets assets
COPY clipper clipper
EXPOSE 8420
CMD ["python", "-m", "clipper", "serve", "--host", "0.0.0.0"]
