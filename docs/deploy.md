# Deploying the public demo

The live demo runs the **frontend on Vercel** and the **API on Google Cloud Run**, both within free
tiers. (Hugging Face Spaces was the original plan, but Docker Spaces on free CPU now need a PRO plan.
`deploy/huggingface/` and `scripts/deploy_space.sh` still work if you have one.)

Live: https://ballast-llmops.vercel.app · API: https://ballast-api-947829320606.us-central1.run.app

## 1. API → Google Cloud Run

Why Cloud Run: the API holds ~630 MB of RAM once its three local ONNX models are loaded (dense
embeddings, BM25, cross-encoder), which rules out 512 MB free tiers. Cloud Run's free tier covers
180,000 vCPU-seconds, 360,000 GiB-seconds and 2 million requests a month; the service scales to zero.
The only expected charge is Artifact Registry storage above 0.5 GB (the image is ~2.6 GB).

```bash
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com
scripts/deploy_cloudrun.sh <project> us-central1 https://<your-app>.vercel.app
```

The script stages only the backend and demo corpus, refuses credential-like strings, and has Cloud Build
build the image for linux/amd64 (so it works from Apple Silicon). Settings: 1 vCPU, 1 GiB, max one
instance (traces, cache and quota state live in that instance), concurrency 40, startup CPU boost,
`BALLAST_CORS_ORIGINS` set to your Vercel origin, 6 questions a minute per visitor.

Secrets are created by you in Secret Manager and only referenced by the service:

```bash
printf '%s' "<groq key>" | gcloud secrets create groq-api-key --data-file=-
printf '%s' "<long random string>" | gcloud secrets create ballast-admin-token --data-file=-
```

Grant the runtime service account `roles/secretmanager.secretAccessor` on both, then run the deploy
script again (or `gcloud run services update ballast-api --set-secrets ...`). Without the Groq key the
API runs on the simulated provider. With the admin token set, chaos, canary and key endpoints are
locked; never put it in `NEXT_PUBLIC_*`, which ships to the browser.

Cost guard: a budget on the billing account with `--credit-types-treatment=exclude-all-credits` alerts
on real usage before credits absorb it. Budgets alert; they do not cap spending.

## 2. Frontend → Vercel

```bash
cd frontend
npx vercel link --project ballast-llmops
printf '%s' "https://<cloud-run-url>" | npx vercel env add NEXT_PUBLIC_API_URL production
npx vercel deploy --prod
```

## 3. Before an interview

Open the site once to wake the API, then send a few questions from the landing page (or run
`scripts/simulate_traffic.py --base-url <api-url> --minutes 2 --rps 0.2`) so the dashboards have
data. Cloud Run storage is in-memory: traces reset when the instance scales to zero.
