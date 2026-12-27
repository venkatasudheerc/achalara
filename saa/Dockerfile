# The portfolio engine: a one-off container, started for a run and gone when it ends.
#   docker compose run --rm saa status
FROM python:3.11-slim

WORKDIR /saa
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

# Not root: the engine needs no rights in the container either.
RUN useradd --create-home engine
USER engine

ENTRYPOINT ["python", "-m", "saa"]
CMD ["status"]
