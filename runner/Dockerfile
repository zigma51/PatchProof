FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
ARG FIXTURE_FINGERPRINT
LABEL org.patchproof.fixture=$FIXTURE_FINGERPRINT
RUN groupadd --gid 10001 verifier && useradd --uid 10001 --gid 10001 --no-create-home verifier
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --no-deps -r /tmp/requirements.txt && mkdir /results && chown verifier:verifier /results
COPY checkout/ /repo/
COPY checks/ /checks/
RUN chmod -R a-w /repo /checks
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/repo PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
WORKDIR /repo
USER 10001:10001
ENTRYPOINT ["python", "-m", "pytest", "-p", "no:cacheprovider", "--junitxml=/results/junit.xml", "--color=no", "-q"]
