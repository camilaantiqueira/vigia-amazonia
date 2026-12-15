#!/usr/bin/env bash
# Cria (uma vez) a infraestrutura do pipeline de focos de calor no Google Cloud.
# Rode da raiz do repositório, depois de `gcloud auth login`.
# Leia antes de rodar: cada bloco pode ser executado separadamente.
set -euo pipefail

PROJETO="${GCP_PROJECT:-vigia-amazonia}"
REGIAO="${GCP_REGION:-us-central1}"
CONTA="vigia-pipelines@${PROJETO}.iam.gserviceaccount.com"
IMAGEM="${REGIAO}-docker.pkg.dev/${PROJETO}/pipelines/vigia-pipelines"

gcloud config set project "$PROJETO"

# --- 1. APIs (uma vez por projeto) ---
gcloud services enable run.googleapis.com cloudscheduler.googleapis.com \
  artifactregistry.googleapis.com secretmanager.googleapis.com cloudbuild.googleapis.com

# --- 2. Conta de serviço com o mínimo de permissões (uma vez) ---
gcloud iam service-accounts create vigia-pipelines --display-name "Vigia Amazônia: pipelines" || true
# o Google leva alguns segundos para "espalhar" a conta nova; espera ela aparecer antes de dar permissões
for i in $(seq 1 12); do
  gcloud iam service-accounts describe "$CONTA" >/dev/null 2>&1 && break
  echo "Esperando a conta de serviço ficar disponível..."; sleep 10
done
sleep 15
gcloud projects add-iam-policy-binding "$PROJETO" --member "serviceAccount:${CONTA}" --role roles/secretmanager.secretAccessor
gcloud projects add-iam-policy-binding "$PROJETO" --member "serviceAccount:${CONTA}" --role roles/run.invoker

# --- 3. Repositório de imagens (uma vez) ---
gcloud artifacts repositories create pipelines --repository-format docker --location "$REGIAO" || true

# --- 4. Segredos do R2 (uma vez; o valor é pedido no terminal e não fica no histórico) ---
for S in r2-account-id r2-key-id r2-secret; do
  if ! gcloud secrets describe "$S" >/dev/null 2>&1; then
    read -r -s -p "Valor de ${S}: " VALOR; echo
    printf '%s' "$VALOR" | gcloud secrets create "$S" --data-file=-
  fi
done

# --- 5. Construir e enviar a imagem (a cada mudança no código) ---
gcloud builds submit pipelines --tag "$IMAGEM"

# --- 6. Criar ou atualizar o job ---
# 2 GiB: além dos focos, o job calcula os incêndios lendo do R2 as terras, os embargos e o CAR.
# Se uma execução falhar por memória ("Memory limit exceeded" no log), suba para 4Gi.
ARGS=(--image "$IMAGEM" --region "$REGIAO" --memory 2Gi --cpu 1
  --max-retries 1 --task-timeout 20m
  --service-account "$CONTA"
  --command python --args=-m,fogo.main
  --set-env-vars R2_BUCKET=vigia-mapas,RECORTE=norte_nordeste
  --set-secrets R2_ACCOUNT_ID=r2-account-id:latest,R2_KEY_ID=r2-key-id:latest,R2_SECRET=r2-secret:latest)
gcloud run jobs create fogo "${ARGS[@]}" 2>/dev/null || gcloud run jobs update fogo "${ARGS[@]}"

# --- 7. Testar uma execução e ver o resultado ---
gcloud run jobs execute fogo --region "$REGIAO" --wait

# --- 8. Agendar a cada 30 minutos (uma vez) ---
gcloud scheduler jobs create http fogo-30min --location "$REGIAO" \
  --schedule "*/30 * * * *" --time-zone "America/Sao_Paulo" \
  --uri "https://run.googleapis.com/v2/projects/${PROJETO}/locations/${REGIAO}/jobs/fogo:run" \
  --http-method POST \
  --oauth-service-account-email "$CONTA" || echo "Agendamento já existe."

echo "Pronto. Logs: gcloud run jobs executions list --job fogo --region ${REGIAO}"
