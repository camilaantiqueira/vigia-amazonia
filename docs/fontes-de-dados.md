# Fontes de dados

Situação de cada camada. Atualize esta tabela quando uma camada sair do exemplo e passar a usar dado real.

| Camada | Fonte | Acesso | Frequência | Situação |
| --- | --- | --- | --- | --- |
| Focos de calor | INPE, Programa Queimadas | CSV a cada 10 min em dataserver-coids.inpe.br/queimadas/queimadas/focos/csv/10min/ | 30 min | Pipeline pronto (`pipelines/fogo`) |
| Focos de calor | NASA FIRMS | API com chave gratuita | 30 min | A fazer |
| Alertas de desmatamento | INPE, DETER (TerraBrasilis) | WFS / download | Diária | A fazer |
| Áreas embargadas | Ibama, plataforma Pamgia (`01_Publicacoes_Bases/adm_embargos_ibama_a`, ArcGIS REST) | GeoJSON paginado (2.000 por pedido), só no recorte; **sem nome, CPF/CNPJ, nome do imóvel nem textos livres** | Diária no Ibama; semanal aqui | Pronto. Cruzado com CAR (informativo) e incêndios (fogo em área embargada grave = prioridade máxima) |
| Embargos do ICMBio, assentamentos do Incra, SIGEF, áreas não destinadas | Pamgia (mesma pasta) | ArcGIS REST | Variável | A fazer |
| Alertas não oficiais | Global Forest Watch (GLAD, RADD) | API | Semanal | A fazer |
| Terras indígenas | Funai | GeoServer (SHAPE-ZIP) | Mensal | Pipeline pronto (`pipelines/territorios`) |
| Unidades de conservação | MMA, CNUC | Shapefile (versão 2025_08; a de 2026_03 só está no SharePoint) | Mensal | Pipeline pronto |
| Florestas públicas (destinadas e não destinadas) | SFB, CNFP | Shapefile no portal mapas.florestal.gov.br (CNFP 2025_2) | Mensal | Pipeline pronto; confirmar a coluna que indica "não destinada" |
| Glebas, assentamentos, quilombos | Incra, acervo fundiário | Shapefile | Mensal | A fazer |
| Incêndios (focos agrupados) | Calculado a partir do INPE | Grade de 375 m, gravidade 0–100 (ativo agora, extensão, crescimento), etiqueta NOVO, contexto TI/UC/floresta/CAR | A cada 30 min, junto com os focos | Pronto (`pipelines/incendios`) |
| Imóveis rurais | SICAR | GeoServer público (WFS `sicar:sicar_imoveis_<uf>`), GeoJSON paginado, sem captcha. Estados inteiros em `CAR_UFS` ou municípios em `CAR_MUNICIPIOS`. **Publicado por estado**: `territorios/car/<UF>.pmtiles` (mapa), `<UF>_indice.json` (busca e painel), `<UF>.gpkg` (incêndios), `estados.json` e `cobertura.geojson` | Semanal | Pronto; no mapa, a pessoa escolhe o estado |
| Fundo de satélite e alertas de radar | Copernicus (Sentinel-2 e Sentinel-1) via Earth Engine | Earth Engine | Semanal / diária | A fazer |
| Limite da Amazônia Legal | IBGE | Shapefile → `pipelines/common/dados/amazonia_legal.geojson` | Raramente | A baixar |

## Pontos a confirmar

- Fuso horário do nome dos arquivos de 10 min do INPE e da coluna `data` (o pipeline assume UTC).
- Se os servidores do governo respondem bem a partir da região `us-central1` do Google Cloud.
- Licença e forma de citação de cada fonte, para exibir no site.
