FROM python:3.13-slim AS runtime

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir .

ENTRYPOINT ["pgwhy"]

FROM python:3.13-slim AS test

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY tests ./tests
RUN pip install --no-cache-dir ".[test]"

ENTRYPOINT ["python", "-m", "pytest"]
