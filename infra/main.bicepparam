using 'main.bicep'

param appName = 'mdash'
param environmentName = 'staging'
param containerImage = 'ghcr.io/contoso/mdash:latest'
param corsAllowedOrigins = 'https://staging.mdash.contoso.com'
