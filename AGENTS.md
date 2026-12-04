# AGENTS.md

GitOps repo (YAML only, no code): a single-node k3s cluster deployed entirely by ArgoCD from this tree. Changes are manifests, not applications.

## Layout

- `clusters/homelab/` — cluster bootstrap root; Argosync starts here. It just includes `apps/argocd-apps`.
- `apps/argocd-apps/` — one Argo CD `Application` manifest per app + cluster infra (sops-secrets-operator, external-secrets, cert-manager, nvidia). These point ArgoCD at each app dir.
- `apps/<name>/` — the actual manifests for each app (deployment, ingress, pvc, resourcequota, ...). Add a new app here **and** register an `Application` in `apps/argocd-apps/` or it will never sync.
- `apps/monitoring/alloy/` is its **own** ArgoCD Application (`apps/argocd-apps/alloy.yaml`) nested inside the `monitoring` app — don't assume one dir per app.

## Verification

No tests. CI (`.github/workflows/validate.yml`) is the only gate: it renders **every** `kustomization.yaml` under `apps/` and `clusters/`, then schema-validates strict. Reproduce locally:

```sh
kustomize build <dir> | kubeconform -strict -ignore-missing-schemas -kubernetes-version 1.35.0 -summary
```

CRDs (SopsSecret, ExternalSecret, Traefik middleware, argoproj.io, cert-manager) have no bundled schema and are skipped by `-ignore-missing-schemas` — a broken CRD field will **not** fail validation, so be careful with their fields.

## Secrets

- Never commit plaintext secrets — CI runs gitleaks on the tree.
- External values (tokens, API keys, passwords) are `SopsSecret` resources in `apps/<app>/<name>.sops.yaml`, encrypted with sops + age per `.sops.yaml` (only `data`/`stringData` values are encrypted). Create or edit them **only** with `sops <file>`; never write a `*.sops.yaml` by hand. sops-secrets-operator decrypts them in-cluster.
- Internal random credentials are generated in-cluster by External Secrets Operator (`Password` generator + `ExternalSecret`), never stored in git. For anything a datastore persists, use `refreshPolicy: CreatedOnce` + `creationPolicy: Orphan` + `immutable: true` (see `apps/plane/generated-secrets.yaml` for why all three).
- `.github/scripts/check-sops-encrypted.sh` (CI + pre-commit) rejects plaintext in `*.sops.yaml` and any plain `Secret` with data. gitleaks has no allowlist: a real finding means rotate the value, not excuse it.

## Conventions

- Image tags and Helm chart versions are bumped by Renovate (see `renovate.json`) — don't hand-edit pins in PR work.
- Every user-facing app: ingress with a `*.home.romangzz.com` host, TLS automatic via wildcard cert, Authelia `forwardAuth` at the Traefik level **only if the app has no login of its own** (annotation `traefik.ingress.kubernetes.io/router.middlewares: auth-authelia-forwardauth@kubernetescrd`, middleware in `apps/authelia/middleware.yaml`); apps with their own login (ArgoCD, Plane, qBittorrent, Omada) skip it. Per-app `resourcequota.yaml` + `namespace.yaml`.
- `apps/media/networkpolicy.yaml` deliberately egress-restricts **only** unpackerr and iso-extractor. subgen/whisper and the *arr apps are intentionally excluded (runtime internet/model-download needs) — see the file's header comment before extending it.
