FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY config.py server.py scraper_engine.py ./

ENV HOST=0.0.0.0
ENV PORT=8780

EXPOSE 8780

CMD ["sh", "-c", "uvicorn server:app --host ${HOST} --port ${PORT} --workers 1"]
