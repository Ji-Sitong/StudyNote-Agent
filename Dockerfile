FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -u 10001 -m studyagent
COPY services services
USER studyagent
ENV PYTHONUNBUFFERED=1
CMD ["python","-m","uvicorn","services.agent.api:create_app","--factory","--host","0.0.0.0","--port","8765","--no-access-log"]
