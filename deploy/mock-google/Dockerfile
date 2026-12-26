# Demo-only Google Workspace Directory API stand-in (deploy/mock-google).
# It generates its own service-account key and verifies every signed assertion.
# Never publish this image or expose it outside the compose network.
FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py ./

EXPOSE 8080
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8080"]
