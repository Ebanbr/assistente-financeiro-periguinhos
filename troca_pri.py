"""Troca de arquivos com o Financeiro Chaves (app da Pri), por uma pasta da rede de casa.

- ``financeiro_chaves.csv`` (ela grava, nós lemos): contas da casa. Entra no lugar do Notion, pela mesma
  importação (`notion_import`), e por isso as linhas continuam com fonte "Notion" na planilha: dashboard,
  import da fatura e Custo de vida dependem desse nome.
- ``cartao_c6_bru.csv`` (nós gravamos, ela lê): cada compra do C6 BRU, estorno negativo.

Funções puras, exceto `gravar_csv`. Quem roda é `scripts/troca_pri.py`, no PC do Bruno (o site fica na
nuvem e não enxerga a pasta).
"""
import os
from pathlib import Path

import pandas as pd

from fatura_projection import data_compra_fatura, despesas_da_analise, mascara_credito_cartao

ARQUIVO_PRI = "financeiro_chaves.csv"
ARQUIVO_CARTAO = "cartao_c6_bru.csv"
CARTAO = "C6 BRU"
COLUNAS_PRI = ["data", "descricao", "valor", "tipo", "categoria", "conta", "status"]
STATUS = ["pago", "pendente", "agendado"]   # agendado = pagamento marcado, ainda não pago
COLUNAS_CARTAO = ["data", "descricao", "valor", "categoria", "fatura", "parcela", "situacao"]


def registros_da_pri(df):
    """Linhas do financeiro_chaves.csv → registros no formato que `linhas_do_notion` espera.

    Vale o ``tipo``, não o sinal: há despesas antigas com valor positivo no app dela.
    Qualquer linha fora do combinado levanta ValueError: melhor não atualizar do que perder conta em silêncio.
    """
    faltam = [c for c in COLUNAS_PRI if c not in df.columns]
    if faltam:
        raise ValueError(f"faltam colunas no arquivo da Pri: {', '.join(faltam)}")
    df = df.copy()
    df[COLUNAS_PRI] = df[COLUNAS_PRI].fillna("").astype(str).apply(lambda s: s.str.strip())
    valor = pd.to_numeric(df["valor"], errors="coerce")
    data = pd.to_datetime(df["data"], format="%Y-%m-%d", errors="coerce")
    ruins = (valor.isna() | data.isna() | df["descricao"].eq("")
             | ~df["tipo"].isin(["Receita", "Despesa"]) | ~df["status"].isin(STATUS))
    if ruins.any():
        raise ValueError(f"{int(ruins.sum())} linha(s) do arquivo da Pri fora do formato combinado")
    return [{"Nome": l["descricao"], "Vencimento": l["data"], "Valor": abs(float(v)), "Tipo": l["categoria"],
             "Banco": l["conta"], "Pago": "true" if l["status"] == "pago" else "false", "Rec/Des": l["tipo"]}
            for (_, l), v in zip(df.iterrows(), valor)]


def assinatura(df):
    """Conteúdo das linhas de fonte Notion, sem id nem hora: igual = nada mudou, não precisa gravar."""
    if df.empty or "fonte" not in df.columns:
        return []
    d = df[df["fonte"].astype(str).eq("Notion")]
    forma = "forma_pagamento" if "forma_pagamento" in d.columns else "forma_recebimento"
    return sorted(zip(d["data"].astype(str), d["descricao"].astype(str), d["categoria"].astype(str),
                      pd.to_numeric(d["valor"], errors="coerce").round(2), d[forma].astype(str),
                      d["status"].astype(str)))


def compras_do_cartao(despesas, receitas, fechamentos=None):
    """Todas as compras do C6 BRU: faturas importadas, estornos delas e a fatura ainda não importada.

    ``data`` é a da compra; ``fatura`` é o mês em que ela é cobrada (AAAA-MM). Compra parcelada tem uma linha
    por parcela cobrada, todas com a data da compra: para bater com a fatura, somar por ``fatura``.
    """
    partes = []

    def juntar(df, data, fatura, sinal, situacao):
        partes.append(pd.DataFrame({
            "data": pd.to_datetime(data).dt.strftime("%Y-%m-%d"), "descricao": df["descricao"].astype(str),
            "valor": (pd.to_numeric(df["valor"]) * sinal).round(2), "categoria": df["categoria"].astype(str),
            "fatura": fatura.astype(str).str[:7], "situacao": situacao,
            "parcela": df["parcela"].fillna("").astype(str).replace("Única", "") if "parcela" in df else ""}))

    banco = despesas[despesas["fonte"].eq("C6 Bank") & despesas["banco"].astype(str).str.strip().eq(CARTAO)]
    if not banco.empty:
        compra = pd.to_datetime(data_compra_fatura(banco))
        juntar(banco, compra.fillna(pd.to_datetime(banco["data"])), banco["data"], 1, "importada")
    if not receitas.empty:
        est = receitas[receitas["fonte"].eq("C6 Bank")]
        if not est.empty:
            dia = pd.to_datetime(est["observacao"].astype(str).str.extract(r"(\d{2}/\d{2}/\d{4})")[0],
                                 format="%d/%m/%Y", errors="coerce")
            juntar(est, dia.fillna(pd.to_datetime(est["data"])), est["data"], -1, "importada")
    # fatura aberta: o que foi lançado à mão no crédito e o banco ainda não cobrou (mesma regra do dashboard)
    analise = despesas_da_analise(despesas, fechamentos)
    mao = analise[analise["fonte"].eq("Semanal") & mascara_credito_cartao(analise, CARTAO)]
    if not mao.empty:
        juntar(mao, despesas.loc[mao.index, "data"], mao["data"], 1, "aberta")
    if not partes:
        return pd.DataFrame(columns=COLUNAS_CARTAO)
    return (pd.concat(partes)[COLUNAS_CARTAO]
            .sort_values(["data", "descricao", "valor", "fatura"], kind="stable").reset_index(drop=True))


def gravar_csv(df, destino):
    """Grava num .tmp e renomeia: o app da Pri nunca lê o arquivo pela metade. Devolve False se não mudou."""
    destino = Path(destino)
    conteudo = df.to_csv(index=False, float_format="%.2f", lineterminator="\n").encode("utf-8")
    if destino.exists() and destino.read_bytes() == conteudo:
        return False
    tmp = destino.with_suffix(".tmp")
    tmp.write_bytes(conteudo)
    os.replace(tmp, destino)
    return True
