FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py *.sql ./
USER 10001
CMD ["uvicorn","workspace:app","--host","0.0.0.0"]
