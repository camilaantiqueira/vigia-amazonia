# Vigia Amazônia

Mapa público e aberto que reúne, num só lugar, focos de calor, incêndios, imóveis do CAR, terras indígenas, unidades de conservação, florestas públicas e embargos do Ibama no **Norte e no Nordeste** do Brasil.

**Site:** https://vigia-amazonia.vigiaamazonia.workers.dev

> Projeto em construção. Todas as camadas usam dados públicos oficiais. O CAR ainda está sendo carregado estado por estado.

## O que o mapa mostra

- **Focos de calor** do INPE das últimas 48 h, atualizados a cada 30 minutos.
- **Incêndios**: focos próximos agrupados num mesmo incêndio, com área, duração, situação (ativo, recente ou não detectado) e uma nota de gravidade de 0 a 100.
- **Onde cada incêndio está**: terra indígena, unidade de conservação, floresta pública, assentamento ambiental do Incra, área embargada pelo Ibama, imóvel do CAR e município.
- **Incêndios em destaque**: listas de prioridade máxima (graves em terra pública protegida ou área embargada), graves em imóveis privados, graves em terras identificadas, graves em terras sem identificação e incêndios novos.

## Como funciona

| Parte | Onde roda | O que faz |
| --- | --- | --- |
| `site/` | Cloudflare Workers (arquivos estáticos) | Página em HTML + MapLibre que o público acessa. Cada `git push` na `main` publica uma versão nova |
| `pipelines/fogo` e `pipelines/incendios` | Google Cloud Run Job `fogo`, a cada 30 minutos | Baixa os focos do INPE, monta os incêndios, cruza com as terras e publica no R2 |
| `pipelines/territorios` | No computador, quando as fontes mudam | Terras indígenas, UCs, florestas públicas, embargos, CAR e limites de estados e municípios |
| Arquivos de mapa | Cloudflare R2 (bucket `vigia-mapas`) | PMTiles e GeoJSON lidos pelo site |

O visitante só acessa a Cloudflare. O processamento no Google trabalha nos bastidores.

## Estrutura

```
site/              index.html (abre o mapa) e prototipo/index.html (o mapa)
pipelines/
  common/          funções comuns: envio ao R2 (enviar_r2), conferência dos números (conferir), limites
  fogo/            focos de calor do INPE
  incendios/       agrupamento dos focos em incêndios, gravidade e prioridade
  territorios/     terras indígenas, UCs, florestas públicas, embargos, CAR, estados e municípios
  tests/           testes automáticos dos pipelines
infra/fogo.sh      cria ou atualiza o job do fogo e o agendamento no Google Cloud
docs/              fontes de dados e decisões do projeto
wrangler.jsonc     configuração da publicação do site na Cloudflare
```

## Rodar no seu computador

Pré-requisitos: Python 3.12 (com [uv](https://docs.astral.sh/uv/) ou venv).

```bash
cp .env.example .env          # preencha as chaves do R2, ou deixe só SAIDA_LOCAL=saida
cd pipelines
uv venv --python 3.12 .venv && source .venv/bin/activate
uv pip install -r requirements.txt
python -m pytest -q           # testes
python -m fogo.main           # focos e incêndios
python -m territorios.main    # terras, UCs, florestas públicas, embargos e CAR (estados em CAR_UFS)
python -m common.enviar_r2    # envia a pasta saida/ para o R2 (use --simular para só ver o que mudaria)
python -m common.conferir --ufs MA,PI,CE   # focos de ontem por estado, para comparar com o BDQueimadas
```

Para ver o mapa localmente: na raiz do repositório, `python site/servir.py` e abra http://localhost:8000/site/prototipo/. Por padrão ele lê a pasta `pipelines/saida/`; com `?dados=r2` lê os dados publicados.

**Nunca envie o arquivo `.env` para o GitHub.** Ele tem as chaves do R2 e já está no `.gitignore`.

## Atualizar a nuvem

Depois de subir mudanças em `pipelines/`, no Cloud Shell do Google Cloud:

```bash
cd ~/vigia-amazonia; git pull; export GCP_PROJECT=vigia-amazonia; export GCP_REGION=us-central1; ./infra/fogo.sh
```

## Avisos

- Sobreposições e alertas automáticos são **indícios para verificação**, não prova de irregularidade.
- O site não publica dados pessoais (nome, CPF ou CNPJ). Dos embargos do Ibama, só são usados a área, a data e o número do termo.
- Cada camada mostra a fonte, e o rodapé do mapa tem os links para os dados originais.

## Licença

Código sob a licença MIT (veja `LICENSE`). Os dados pertencem às suas fontes (INPE, Funai, MMA/CNUC, SFB/CNFP, Ibama, SICAR, IBGE, EOX/Copernicus e outras) e seguem as licenças delas.
