# Fontes de dados

Situação de cada camada. Atualize esta tabela quando uma camada sair do exemplo e passar a usar dado real.

| Camada | Fonte | Acesso | Frequência | Situação |
| --- | --- | --- | --- | --- |
| Focos de calor | INPE, Programa Queimadas | CSV a cada 10 min em dataserver-coids.inpe.br/queimadas/queimadas/focos/csv/10min/ | 30 min | Pipeline pronto (`pipelines/fogo`) |
| Focos de calor | NASA FIRMS | API com chave gratuita | 30 min | A fazer |
| Alertas de desmatamento | INPE, DETER (TerraBrasilis) | WFS / download | Diária | A fazer |
| Embargos e autorizações | Ibama (dados abertos, SISCOM) | CSV / shapefile / WFS | Diária | A fazer |
| Alertas não oficiais | Global Forest Watch (GLAD, RADD) | API | Semanal | A fazer |
| Terras indígenas | Funai | Shapefile / WFS | Mensal | A fazer |
| Unidades de conservação | MMA, CNUC | Shapefile | Mensal | A fazer |
| Florestas públicas não destinadas | SFB, CNFP | Shapefile | Mensal | A fazer |
| Glebas, assentamentos, quilombos | Incra, acervo fundiário | Shapefile | Mensal | A fazer |
| Imóveis rurais | SICAR | Download por município/estado | Semanal | A fazer |
| Fundo de satélite e alertas de radar | Copernicus (Sentinel-2 e Sentinel-1) via Earth Engine | Earth Engine | Semanal / diária | A fazer |
| Limite da Amazônia Legal | IBGE | Shapefile → `pipelines/common/dados/amazonia_legal.geojson` | Raramente | A baixar |

## Pontos a confirmar

- Fuso horário do nome dos arquivos de 10 min do INPE e da coluna `data` (o pipeline assume UTC).
- Se os servidores do governo respondem bem a partir da região `us-central1` do Google Cloud.
- Licença e forma de citação de cada fonte, para exibir no site.
