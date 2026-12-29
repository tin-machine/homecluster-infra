FROM python:3.15.3-alpine3.24@sha256:8dd93c7c85ffa0a934cdbc771f47a0ed90866abb0a0a06ecc3a158764db1d9f1
RUN apk add --no-cache openssh-client-default && addgroup -g 10001 collector && adduser -D -u 10001 -G collector collector
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
ENTRYPOINT ["python3", "/app/nas_nfs_collector.py"]
