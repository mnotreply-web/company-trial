# The project's dev image: its whole toolchain, so nothing but Docker is needed on the host.
# BASE_IMAGE comes from .d/project.env (the cli passes it as a build arg). Add the project's tools and
# dependencies below; the source is not copied in, .d/compose.yaml bind-mounts it at /workdir.
ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}
RUN pip install --no-cache-dir pytest==9.2.0
WORKDIR /workdir
