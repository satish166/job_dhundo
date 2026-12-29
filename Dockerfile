FROM public.ecr.aws/awsguru/aws-lambda-adapter:1.1.0 AS aws-lambda-adapter
FROM public.ecr.aws/docker/library/python:3.12-slim

COPY --from=aws-lambda-adapter /lambda-adapter /opt/extensions/lambda-adapter

WORKDIR /var/task

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN DJANGO_DEBUG=False python manage.py collectstatic --noinput

EXPOSE 8080
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--workers", "1", "--threads", "4", "--timeout", "90", "job_dhundo.wsgi:application"]
