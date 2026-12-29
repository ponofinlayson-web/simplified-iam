# Demo-only LDAP directory for the delta-aggregation smoke (deploy/mock-ldap).
# Serves a fake LDAPv3 tree with modifyTimestamp plus an HTTP admin API.
# Never publish this image or expose it outside the compose network.
FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py ./

EXPOSE 389 8080
CMD ["python", "app.py"]
