# Vigia Amazônia

Mapa público e aberto que reúne, num só lugar, focos de fogo, alertas de desmatamento, imóveis do CAR, terras indígenas, unidades de conservação, florestas públicas e embargos da Amazônia Legal.

> Projeto em construção. As camadas do protótipo usam **dados fictícios** até serem ligadas às fontes oficiais.

## Como funciona

| Parte | Onde roda | O que faz |
| --- | --- | --- |
| `site/` | Cloudflare Pages | Site em React + MapLibre que o público acessa |
| `pipelines/` | Google Cloud Run Jobs (agendados) | Baixa as fontes públicas, cruza os dados e publica os arquivos de mapa |
| Arquivos de mapa | Cloudflare R2 | PMTiles, GeoJSON e GeoParquet lidos pelo site |
| `pipelines/satelite/` | Google Earth Engine | Imagens Sentinel-2 e Sentinel-1 |

O visitante só acessa a Cloudflare. O processamento no Google trabalha nos bastidores.

## Estrutura

```
site/              front-end (React + MapLibre); site/prototipo/ tem o protótipo em HTML
pipelines/
  common/          funções comuns: envio ao R2, limite da Amazônia Legal, datas
  fogo/            focos de calor (INPE; NASA FIRMS em seguida)
  territorios/     terras indígenas, unidades de conservação, florestas públicas e CAR
  tests/           testes automáticos dos pipelines
infra/             comandos para criar os jobs e os agendamentos no Google Cloud
docs/              fontes de dados e decisões do projeto
```

## Rodar o pipeline de fogo no seu computador

Pré-requisitos: Python 3.12 e Docker.

```bash
cp .env.example .env          # preencha as chaves do R2, ou deixe SAIDA_LOCAL=saida
cd pipelines
python -m venv .venv && source .venv/bin/activate   # no Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m fogo.main           # grava em saida/ (ou no R2, se SAIDA_LOCAL estiver vazio)
python -m territorios.main    # terras, UCs, florestas públicas e CAR (veja pipelines/territorios/main.py)
python -m pytest              # roda os testes
```

Com Docker (igual à nuvem):

```bash
docker build -t vigia-pipelines pipelines
docker run --rm --env-file .env vigia-pipelines python -m fogo.main
```

## Avisos

- Sobreposições e alertas automáticos são **indícios para verificação**, não prova de irregularidade.
- O site não publica dados pessoais. O download público do CAR já vem sem nome e CPF.
- Cada camada mostra a fonte e a data da última atualização.

## Licença

Código sob a licença MIT (veja `LICENSE`). Os dados pertencem às suas fontes (INPE, NASA, Ibama, SFB, Funai, MMA, Copernicus e outras) e seguem as licenças delas.
