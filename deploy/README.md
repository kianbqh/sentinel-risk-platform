# Deployment recipes

`k8s/` retains the scoring deployment, service, probes, rolling update and HPA examples. `terraform/` contains the AWS network, ECS/Fargate, ECR and load-balancer definitions imported with the original deployment history.

The integrated runtime is the root Compose stack. Terraform checks use:

```bash
terraform -chdir=deploy/terraform fmt -check -recursive
terraform -chdir=deploy/terraform init -backend=false -input=false
terraform -chdir=deploy/terraform validate
```

No AWS resources are applied by the platform runner or workflow. The CI job validates the definitions without a cloud account. Local evidence comes from the [Compose integration](../results/integration/).

The [serverless scoring module](aws/README.md) runs the same model through API Gateway, Lambda, S3 and DynamoDB. I deployed its SAM template in Oregon for a temporary load test. At 25 requests/s, all 1,500 scores succeeded. At 50 requests/s, six requests returned HTTP 503. The module README includes handler timings, cold starts and the teardown receipt. A Moto mode exercises its data path locally.
