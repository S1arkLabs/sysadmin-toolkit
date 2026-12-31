FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-rus && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml README.md LICENSE ./
COPY sysadmin_toolkit ./sysadmin_toolkit
RUN pip install --no-cache-dir ".[web,detection,auth,postgres,labels]" "gunicorn>=23,<24" && useradd --uid 10001 --create-home inventory
USER 10001
EXPOSE 8000
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "2", "--threads", "2", "--timeout", "90", "sysadmin_toolkit.production:create_production_app()"]
