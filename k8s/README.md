# Kubernetes Manifests

Alternative to the Azure App Service deployment in `infra/`. Use this for AKS or any vanilla Kubernetes target.

## Resources

| File | Purpose |
|---|---|
| `namespace.yaml` | `mdash` namespace |
| `configmap.yaml` | Non-secret runtime configuration |
| `secret.example.yaml` | Template for `JWT_SECRET` — do not commit real values |
| `deployment.yaml` | 3-replica rolling deployment with readiness/liveness probes and hardened pod security |
| `service.yaml` | ClusterIP service on port 80 |
| `ingress.yaml` | NGINX ingress with cert-manager TLS |
| `hpa.yaml` | HorizontalPodAutoscaler, 3 → 10 replicas |
| `pdb.yaml` | PodDisruptionBudget guaranteeing 2 pods during voluntary disruptions |
| `networkpolicy.yaml` | Default-deny network policy with egress for DNS and outbound HTTPS |

## Apply

```bash
# Provision a real secret (do not commit)
kubectl -n mdash create secret generic mdash-secrets \
  --from-literal=JWT_SECRET="$(openssl rand -hex 32)"

# Apply everything via kustomize
kubectl apply -k k8s/
```

## Production guidance

- Source secrets from Azure Key Vault using the [Secrets Store CSI driver](https://learn.microsoft.com/azure/aks/csi-secrets-store-driver) rather than raw Secret manifests.
- Pin the container image to an immutable digest (`ghcr.io/contoso/mdash@sha256:...`) in `kustomization.yaml` before promoting to production.
- Replace `cert-manager.io/cluster-issuer: letsencrypt-prod` with your organization's issuer.
