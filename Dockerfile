FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN useradd --no-create-home appuser
# Owned by appuser, so it is readable whatever the file permissions were on the build machine.
COPY --chown=appuser:appuser app ./app
USER appuser
EXPOSE 8000
# The access log is off because it prints full URLs. app/logs.py writes safe request logs.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
