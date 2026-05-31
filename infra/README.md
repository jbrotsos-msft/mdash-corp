# Azure Infrastructure

This directory contains the [Bicep](https://learn.microsoft.com/azure/azure-resource-manager/bicep/) templates used to provision MDash on Azure.

## Resources deployed

| Resource | Purpose |
|---|---|
| App Service Plan (Linux) | Hosts the containerized app |
| Web App for Containers | Runs the MDash gunicorn image, fronted by HTTPS |
| Application Insights | Request, dependency, and exception telemetry |
| Log Analytics workspace | Backing store for App Insights and platform logs |
| Key Vault | Stores `jwt-secret` and other runtime secrets; consumed via managed identity |

The production deployment additionally provisions a `staging` deployment slot for blue/green rollouts.

## Local deploy

```bash
az group create --name rg-mdash-staging --location westus2

az deployment group create \
  --resource-group rg-mdash-staging \
  --template-file main.bicep \
  --parameters main.bicepparam
```

CI/CD invokes the same template via the `Deploy` workflow using OIDC federated credentials.
