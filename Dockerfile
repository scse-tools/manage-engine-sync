FROM python:3.14-slim-trixie

WORKDIR /app

COPY run-sync.sh manage-engine-case-sync.py MANAGE_ENGINE.py STELLAR_UTIL.py LOGGER_UTIL.py requirements.txt /app/

RUN mkdir -p /app/data
RUN chmod o+rwx /app/run-sync.sh

RUN pip install --no-cache-dir -r requirements.txt

CMD ["/app/run-sync.sh"]
