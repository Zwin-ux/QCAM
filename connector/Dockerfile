FROM python:3.12.16-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
ENV PORT=8080
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --disable-pip-version-check --no-cache-dir --no-deps --require-hashes --only-binary=:all: -r requirements.txt
COPY source/ ./source/
COPY site/ ./site/
COPY widget/ ./widget/
COPY app.py component.py delivery.py outputs.py pages.py parts.py rpc.py LICENSE ./
RUN sha256sum --strict --check source/SHA256SUMS && chmod -R a+rX /app
USER 10001:10001
EXPOSE 8080
CMD ["python", "-IB", "app.py"]
