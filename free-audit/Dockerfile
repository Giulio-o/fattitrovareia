FROM python:3.12-slim
WORKDIR /app
COPY audit.py server.py index.html check.js handoff.js style.css /app/
USER 65532:65532
ENV PYTHONDONTWRITEBYTECODE=1 FT_AUDIT_BIND=0.0.0.0 FT_AUDIT_PORT=8099
EXPOSE 8099
CMD ["python", "server.py"]
