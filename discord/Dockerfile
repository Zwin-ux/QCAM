FROM node:26.15.1-bookworm-slim AS node
FROM python:3.12.16-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
RUN apt-get update && apt-get install -y --no-install-recommends libstdc++6 libatomic1 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=node /usr/local/bin/node /usr/local/bin/node
WORKDIR /app
COPY connector/source ./connector/source
COPY connector/widget/mesh.js ./connector/widget/
COPY discord/app.mjs discord/pages.mjs discord/parts.mjs discord/model.py discord/reviews.mjs discord/review.html ./discord/
COPY LICENSE ./
ENV QCAM_BIND=public PORT=8080
RUN cd connector && sha256sum --check --strict source/SHA256SUMS && cd .. && chmod -R a+rX /app
USER 10001:10001
RUN node --input-type=module -e "import {render} from './discord/parts.mjs'; const part = await render({kind:'example'}); if (!part.stl) process.exit(1)"
EXPOSE 8080
CMD ["node", "discord/app.mjs"]
