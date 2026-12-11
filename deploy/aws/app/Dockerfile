# Lambda container image. boto3 ships with the base image; inference is pure Python,
# so no extra dependencies are installed -> small image, fast cold start.
FROM public.ecr.aws/lambda/python:3.12
COPY features.py model.py feature_store.py handler.py ${LAMBDA_TASK_ROOT}/
CMD ["handler.lambda_handler"]
