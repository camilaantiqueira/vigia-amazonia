"""Servidor MCP do Vigia Amazônia: deixa assistentes de IA consultarem os dados do mapa.

O assistente lê o nome, a descrição e os parâmetros de cada ferramenta e decide sozinho
quando chamá-la. Por isso, os textos deste arquivo fazem parte do programa: mudar uma
descrição muda o comportamento do assistente.

Só leitura: nenhuma ferramenta grava, apaga ou usa chaves.

Rodar:  python servidor.py            (fica em http://127.0.0.1:8000/mcp)
"""
from __future__ import annotations

from typing import Annotated, Literal

import requests
import uvicorn
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

import dados

UF = Literal["AC", "AL", "AM", "AP", "BA", "CE", "MA", "PA", "PB", "PE", "PI", "RN", "RO", "RR", "SE", "TO"]

AVISO = ("Dados automáticos de satélite cruzados com bases públicas. São indícios para verificação: não provam crime, "
         "causa nem autoria. O satélite não vê através de nuvens, então ausência de detecção não garante ausência de fogo.")

mcp = MCPServer(
    "Vigia Amazônia",
    website_url="https://vigia-amazonia.org",
    instructions=(
        "Incêndios e terras no Norte e no Nordeste do Brasil, a partir de dados públicos (INPE, Funai, MMA, SFB, Ibama, SICAR). "
        "Ao responder, diga de quando são os dados. Trate as sobreposições como indícios: nunca afirme que um proprietário "
        "ou uma pessoa cometeu crime ou causou um incêndio."
    ),
)


class Incendio(BaseModel):
    municipio: str
    situacao: str
    gravidade: int = Field(description="0 a 100, medida só pelo fogo (atividade, extensão e crescimento). 50 ou mais é grave. Não considera o lugar.")
    prioridade_maxima: bool = Field(description="Grave E dentro de terra pública protegida ou de área embargada pelo Ibama.")
    novo: bool = Field(description="Primeira detecção nas últimas 6 horas.")
    onde: str = Field(description="Terra indígena, unidade de conservação, floresta pública, área embargada ou imóveis do CAR tocados pelo fogo.")
    area_ha: float
    area_estimada: bool = Field(description="Se verdadeiro, a área vem de satélites menos precisos e tende a ser maior que a real.")
    primeira_deteccao: str
    ultima_deteccao: str
    latitude: float
    longitude: float
    ver_no_mapa: str


class Contagem(BaseModel):
    ativos_ultimas_6h: int
    vistos_entre_6h_e_24h: int
    sem_deteccao_ha_mais_de_24h: int


class Resposta(BaseModel):
    lugar: str
    encontrados: int = Field(description="Total que atende aos filtros. A lista pode mostrar menos.")
    contagem: Contagem = Field(description="Todos os incêndios das últimas 48 h no lugar, sem o filtro de gravidade.")
    incendios: list[Incendio]
    dados_atualizados_em: str = Field(description="Horário em UTC. Brasília é UTC-3.")
    minutos_desde_a_atualizacao: int
    dados_atrasados: bool
    aviso: str


@mcp.tool(
    title="Incêndios ativos",
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True),
)
def incendios_ativos(
    municipio: Annotated[str | None, Field(description="Nome do município, com ou sem estado: 'Altamira' ou 'Altamira (PA)'. Vazio: toda a região.")] = None,
    uf: Annotated[UF | None, Field(description="Sigla do estado, para listar o estado inteiro ou separar municípios de mesmo nome.")] = None,
    incluir_recentes: Annotated[bool, Field(description="Inclui também os vistos pela última vez entre 6 e 24 horas atrás.")] = False,
    gravidade_minima: Annotated[int, Field(ge=0, le=100, description="Use 50 para ver só os graves.")] = 0,
    limite: Annotated[int, Field(ge=1, le=50, description="Quantos incêndios listar, do mais grave para o menos grave.")] = 10,
) -> Resposta:
    """Lista os incêndios no Norte e no Nordeste do Brasil vistos por satélite nas últimas 6 horas.

    Use para perguntas como "tem fogo em Altamira agora?" ou "quais os incêndios mais graves do Pará?".
    Se não houver nenhum ativo, olhe `contagem`: pode haver fogo visto há mais de 6 horas que ainda não apagou.
    Nesse caso, chame de novo com incluir_recentes=true antes de dizer que não há fogo.
    A gravidade mede só o fogo, não o lugar. Abaixo de 50, diga o número sem chamar de "baixa" ou "pouco importante",
    e destaque os incêndios em terra indígena ou outra área protegida, seja qual for a nota.
    Não cobre outras regiões do Brasil nem mais de 48 horas atrás."""
    try:
        nomes = dados.achar_municipios(dados.ler(dados.MUNICIPIOS), municipio, uf) if municipio and municipio.strip() else None
        colecao, status = dados.ler(dados.INCENDIOS), dados.ler(dados.STATUS)
    except dados.MunicipioDesconhecido as e:
        raise ToolError(str(e)) from e
    except (requests.RequestException, ValueError) as e:
        raise ToolError("Não consegui ler os dados do Vigia Amazônia agora. Tente de novo em alguns minutos.") from e

    minutos = dados.idade_minutos(status["atualizado_em"])
    return Resposta(
        lugar=", ".join(nomes) if nomes else uf or "Norte e Nordeste",
        **dados.buscar(colecao, nomes, None if nomes else uf, incluir_recentes, gravidade_minima, limite),
        dados_atualizados_em=status["atualizado_em"],
        minutos_desde_a_atualizacao=minutos,
        dados_atrasados=minutos > dados.ATRASO_MAX_MIN,
        aviso=AVISO,
    )


if __name__ == "__main__":
    # O assistente mantém uma conexão aberta com o servidor. Sem um limite de tempo, o Ctrl+C
    # ficaria esperando essa conexão fechar; assim, o servidor desliga em até 2 segundos.
    uvicorn.run(mcp.streamable_http_app(), host="127.0.0.1", port=8000, timeout_graceful_shutdown=2)
