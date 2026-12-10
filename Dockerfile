FROM python:3.11-slim
WORKDIR /work
ENV PYTHONPATH=/work/src PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PAGEHOLD_DB=/data/pagehold.sqlite3
COPY src ./src
COPY sample_data ./sample_data
EXPOSE 20460
CMD ["python3", "-m", "pagehold", "serve", "--host", "0.0.0.0", "--port", "20460"]
