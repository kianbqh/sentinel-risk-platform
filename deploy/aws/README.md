# Serverless fraud scoring

I use this module to run the platform's transaction scorer behind an HTTP API. The Lambda handler loads its model from S3, updates minute buckets in DynamoDB, and stores each prediction for lookup. The same handler runs locally with Moto.

```text
POST /score → API Gateway → Lambda → read model from S3 on first use
                                   → update and read DynamoDB minute buckets
                                   → score transaction and store prediction
                                   → emit CloudWatch metrics
```

The model comes from the platform's [serving artifacts](../../serving/model), trained on the ULB / Worldline credit-card fraud dataset. The exporter folds the scaler into the logistic regression weights at load time. The Lambda runtime uses Python's standard library for the numerical work. Its 34 inputs match the serving contract. The online store reads the current minute and 60 preceding minute buckets. The Spark pipeline uses an exact one-hour window, so transactions at the leading boundary can produce different features.

## Run locally

From `deploy/aws/` on Linux or WSL with Python 3.12 and Make:

```sh
make setup
make export-model
make test
make local
```

In a second terminal, `make loadtest-local` sends synthetic transactions to `127.0.0.1:8080` for 30 seconds and writes `results/loadtest_local.json`. The local store and model bucket are emulated by Moto. `GET /health` reports the loaded model, and `GET /predictions/{txn_id}` retrieves a scored transaction. For an alternative container setup see [docker-compose.yml](docker-compose.yml).

## Model parity

I ran the plain-Python predictor on the platform's [474 fixed scoring examples](../../streaming/model/sklearn_parity.csv). The largest absolute difference from the recorded scikit-learn probability was **6.66e-16**, within the 1e-9 tolerance. [Measured result](../../results/serverless/fixture-parity.json)

## AWS configuration

The [SAM template](infra/template.yaml) defines a Lambda container, an HTTP API, a versioned model bucket, two DynamoDB tables and CloudWatch metrics, alarms and a dashboard. With AWS credentials, SAM CLI and Docker, use `make deploy`, `make loadtest-aws` and `make teardown`. The deployment script uploads the model and checks a scoring request. I used a dedicated ECR repository for the measured run and pinned the image by digest.

For a new run, keep the `results/deployment.json` receipt until teardown finishes. The Make targets use SAM's standard packaging helpers. Teardown verifies the application stack and model bucket, and reports any retained SAM-managed image repository. Shared packaging resources can persist in your account. The December run used a dedicated repository and removed it.

## AWS measurements

On December 11, 2026 I sent synthetic seed-7 transactions from a WSL client to the API in `us-west-2`. I checked the model's health response, scored one transaction and retrieved its stored prediction. A 50-request warm-up preceded three one-minute trials. All transactions in the load test used the default entity, so their minute-bucket updates shared a DynamoDB partition key.

| Offered req/s | Valid scores / attempts | HTTP 503 | Valid scores/s | Client p50 / p99 (ms) | Handler p50 / p99 (ms) | Scheduled arrival to response p99 (ms) |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 600 / 600 | 0 | 10.0 | 81.46 / 130.16 | 16.73 / 26.04 | 131.46 |
| 25 | 1,500 / 1,500 | 0 | 25.0 | 81.29 / 126.52 | 17.58 / 30.10 | 146.23 |
| 50 | 2,994 / 3,000 | 6 | 49.8 | 84.28 / 279.19 | 19.98 / 34.63 | 329.89 |

Client latency starts when the request leaves the load generator's concurrency gate. The last column also includes any wait since the planned arrival. Both use successful responses whose transaction ID matched the request. At the highest offered rate, 0.20% returned HTTP 503. This was one trial per rate. [Stage reports and run summary](../../results/serverless/aws-20261211/summary.json)

Across smoke checks, warm-up and timed trials, API Gateway counted **5,157 requests**, including **six 5xx responses**. Lambda counted **5,151 invocations, six throttles and zero function errors**. Its logs contained 5,151 REPORT lines and ten cold initializations. Median Init Duration was **492.18 ms**, ranging from **441.87 to 750.14 ms** at 512 MB. The first metric snapshot missed the final service totals. A second read of the same minute buckets reconciled the counts. [CloudWatch counters](../../results/serverless/aws-20261211/cloudwatch-metrics.json)

ECR reported **192,199,374 bytes** for the compressed image. Docker reported **519,706,676 bytes** locally. After the run I removed the model version, stack and image repository, then verified resource deletion. The endpoint was temporary. Cost Explorer access was disabled on this account at teardown, so the final experiment cost is unknown. [Image and deletion receipts](../../results/serverless/aws-20261211/summary.json)
