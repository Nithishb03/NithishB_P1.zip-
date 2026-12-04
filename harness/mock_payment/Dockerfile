FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv
RUN pip install --no-cache-dir "fastapi>=0.115.0,<1.0.0" "uvicorn[standard]>=0.32.0,<1.0.0"

COPY server.py ./server.py

EXPOSE 8001
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8001"]
