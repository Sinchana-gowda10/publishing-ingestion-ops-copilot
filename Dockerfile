FROM python:3.12-slim AS build
WORKDIR /build
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --no-compile --prefix=/install -r requirements.txt
COPY pyproject.toml README.md ./
COPY src ./src
RUN python -m pip install --no-cache-dir --no-compile --no-deps --prefix=/install .

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 INKWELL_ROOT=/app INKWELL_OUTPUT_DIR=/data
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin inkwell \
    && mkdir /data && chown inkwell /data
COPY --from=build /install /usr/local
WORKDIR /app
COPY prompts ./prompts
COPY kb ./kb
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=4s --start-period=20s --retries=5 \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=3)"]
CMD ["uvicorn", "inkwell.api:app", "--host", "0.0.0.0", "--port", "8000"]
