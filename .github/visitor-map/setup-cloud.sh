#!/usr/bin/env bash
# Run once in Google Cloud Shell with a dedicated project ID as the argument.
set -euo pipefail
project="${1:?Pass the Google Cloud project ID, not its numeric project number.}"
number="$(gcloud projects describe "$project" --format='value(projectNumber)')"
[[ "$number" =~ ^[0-9]+$ ]]
account="homepage-map@$project.iam.gserviceaccount.com"
pool="projects/$number/locations/global/workloadIdentityPools/homepage-map"
condition="assertion.repository_id=='888581173' && assertion.repository_owner_id=='176784423' && assertion.ref=='refs/heads/main' && assertion.workflow_ref=='Weiran-Xiong/weiran-xiong.github.io/.github/workflows/visitor-map.yml@refs/heads/main' && (assertion.event_name=='schedule' || assertion.event_name=='workflow_dispatch')"
mapping="google.subject=assertion.sub,attribute.repository_id=assertion.repository_id"

gcloud services enable analyticsdata.googleapis.com iam.googleapis.com \
  iamcredentials.googleapis.com sts.googleapis.com --project="$project"
if ! gcloud iam service-accounts describe "$account" --project="$project" >/dev/null 2>&1; then
  gcloud iam service-accounts create homepage-map --project="$project" \
    --display-name="Academic homepage visitor map"
fi
if ! gcloud iam workload-identity-pools describe homepage-map --location=global \
     --project="$project" >/dev/null 2>&1; then
  gcloud iam workload-identity-pools create homepage-map --location=global \
    --project="$project" --display-name="Homepage map only"
fi
if ! gcloud iam workload-identity-pools providers describe github \
     --project="$project" --location=global --workload-identity-pool=homepage-map >/dev/null 2>&1; then
  gcloud iam workload-identity-pools providers create-oidc github \
    --project="$project" --location=global --workload-identity-pool=homepage-map \
    --issuer-uri="https://token.actions.githubusercontent.com" \
    --attribute-mapping="$mapping" --attribute-condition="$condition"
fi
actual="$(gcloud iam workload-identity-pools providers describe github \
  --project="$project" --location=global --workload-identity-pool=homepage-map \
  --format='value(attributeCondition)')"
if [[ "$actual" != "$condition" ]]; then
  echo "Existing provider has different access restrictions. No role granted." >&2
  exit 1
fi
gcloud iam service-accounts add-iam-policy-binding "$account" --project="$project" \
  --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/$pool/attribute.repository_id/888581173"
printf '\nGA4 Viewer email: %s\nproject_id: %s\nproject_number: %s\n' "$account" "$project" "$number"
