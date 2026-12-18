# Fontes de dados

Situação de cada camada. Os detalhes do processamento estão em [METODOLOGIA.md](METODOLOGIA.md).

## No mapa

| Camada | Fonte | Acesso | Atualização no site | Situação |
| --- | --- | --- | --- | --- |
| Focos de calor | INPE, Programa Queimadas | CSV a cada 10 min em dataserver-coids.inpe.br/queimadas/queimadas/focos/csv/10min/ (e arquivos diários, para o histórico de 7 dias) | a cada 30 min, na nuvem | Pronto (`pipelines/fogo`) |
| Incêndios (focos agrupados) | calculado a partir do INPE | grade de 375 m, gravidade 0–100, etiqueta NOVO, contexto de terra, contagens de 48 h, 3 e 7 dias | a cada 30 min, junto com os focos | Pronto (`pipelines/incendios`) |
| Terras indígenas | Funai | GeoServer (WFS) | manual; a data aparece no mapa | Pronto (`pipelines/territorios`) |
| Unidades de conservação | MMA, CNUC | shapefile (versão 2025_08) | manual | Pronto |
| Florestas públicas (destinadas, não destinadas, propriedade não identificada) | SFB, CNFP | shapefile no portal mapas.florestal.gov.br (CNFP 2025_2); tipo A, B e C | manual | Pronto |
| Áreas embargadas | Ibama, plataforma Pamgia (`01_Publicacoes_Bases/adm_embargos_ibama_a`, ArcGIS REST) | GeoJSON paginado (2.000 por pedido), só no recorte; **sem nome, CPF/CNPJ, nome do imóvel nem textos livres** | manual | Pronto. Cruzado com o CAR (informativo) e com os incêndios (fogo grave em área embargada = prioridade máxima) |
| Imóveis rurais (CAR) | SICAR | GeoServer público (WFS `sicar:sicar_imoveis_<uf>`), GeoJSON paginado. Publicado por estado: `car/<UF>.pmtiles` (mapa), `car/<UF>_risco.geojson` (mancha), `car/blocos/<UF>/` (incêndios), `car/busca/<UF>/<município>.json` (busca), `estados.json` e `cobertura.geojson` | manual | Pronto em AC, AM, AP, MA, PA, RO, RR e TO; faltam os outros estados do Nordeste |
| Limites de estados e municípios | IBGE, API de malhas | GeoJSON | manual | Pronto |
| Mapas de fundo | Sentinel-2 cloudless 2023 (EOX) e OpenStreetMap | quadradinhos de mapa (WMTS) | — | Pronto |

## A fazer

| Camada | Fonte | Acesso |
| --- | --- | --- |
| Focos de calor (segunda fonte, para conferência) | NASA FIRMS | API com chave gratuita |
| Alertas de desmatamento | INPE, DETER (TerraBrasilis) | WFS / download |
| Embargos do ICMBio, assentamentos do Incra, SIGEF | Pamgia (mesma pasta dos embargos) | ArcGIS REST |
| Glebas, assentamentos, territórios quilombolas | Incra, acervo fundiário | shapefile |
| Alertas não oficiais | Global Forest Watch (GLAD, RADD) | API |
| Alertas de radar | Copernicus (Sentinel-1) via Earth Engine | Earth Engine |
| Limite oficial da Amazônia Legal | IBGE | shapefile → `pipelines/common/dados/amazonia_legal.geojson` (hoje o recorte usa um retângulo) |

## Conferido

- **Fuso horário do INPE:** UTC. O arquivo diário do INPE chama a coluna de data de `data_hora_gmt`, e o pipeline trata os dois tipos de arquivo como UTC.
- **INPE a partir do Google Cloud (`us-central1`):** o robô do fogo baixa os arquivos normalmente a cada 30 min.

## Licenças e créditos

Conferido em 18/12/2026. O site cita cada fonte no rodapé do painel e mostra o crédito do mapa de fundo sempre à vista, no canto do mapa.

| Fonte | Licença ou condição de uso | Como o site cita |
| --- | --- | --- |
| INPE, Programa Queimadas | dados abertos do governo federal (Plano de Dados Abertos do INPE); uso livre com citação | "Programa Queimadas/INPE", no rodapé |
| MMA, CNUC | Creative Commons Atribuição, no portal dados.mma.gov.br | "MMA/CNUC", no rodapé |
| SFB, CNFP | Creative Commons Attribution, no portal dados.florestal.gov.br | "SFB/CNFP", no rodapé |
| Funai | sem licença explícita no GeoServer; dado público, usado com citação | "Funai", no rodapé |
| SICAR | sem licença explícita; o CAR é público por lei (Código Florestal), usado com citação | "SICAR", no rodapé |
| Ibama, Pamgia | sem licença explícita no serviço; dado público, usado com citação e sem dados pessoais | "Ibama", no rodapé |
| IBGE | uso livre, com crédito ao IBGE | "IBGE", no rodapé |
| Sentinel-2 cloudless 2023 (EOX) | CC BY-NC-SA 4.0: uso não comercial, com o crédito exato da EOX, visível junto do mapa | "Sentinel-2 cloudless - https://s2maps.eu by EOX IT Services GmbH (Contains modified Copernicus Sentinel data 2023)", sempre à vista no mapa |
| OpenStreetMap | ODbL, com crédito visível | "© OpenStreetMap contributors", à vista quando o mapa de ruas está ligado |

**Atenção:** a licença da EOX é **não comercial**. Se o projeto passar a ter fins comerciais (venda de serviço, anúncios), é preciso uma licença comercial da EOX ou outro mapa de fundo.

Para Funai, SICAR e Ibama, que não publicam uma licença explícita, vale manter a citação da fonte e, se o projeto crescer, pedir confirmação por escrito a cada órgão.
