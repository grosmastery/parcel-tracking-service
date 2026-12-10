FROM python:3.12-slim
WORKDIR /srv
RUN pip install --no-cache-dir fastapi==0.115.6 "uvicorn[standard]==0.34.0"
COPY app.py .
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "9000"]
