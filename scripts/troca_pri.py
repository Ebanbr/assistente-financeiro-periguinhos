"""Troca com o Financeiro Chaves (app da Pri). Roda no PC do Bruno, na rede de casa.

    python scripts/troca_pri.py --pasta "<pasta troca>"             simula (não grava nada)
    python scripts/troca_pri.py --pasta "<pasta troca>" --receber   contas da casa → planilha
    python scripts/troca_pri.py --pasta "<pasta troca>" --enviar    compras do cartão → pasta

A pasta também pode vir da variável TROCA_PRI (o caminho não fica no repositório, que é público).
Só abre os dois CSVs da pasta; nunca o banco de dados do app dela.
"""
import argparse
import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

import utils  # noqa: E402
from notion_import import linhas_do_notion, mesclar_notion  # noqa: E402
from troca_pri import (ARQUIVO_CARTAO, ARQUIVO_PRI, assinatura, compras_do_cartao, gravar_csv,  # noqa: E402
                       registros_da_pri)

QUEDA_MAXIMA = 0.5   # arquivo com menos da metade do que já temos = falha, como no sync do Notion


def receber(pasta, despesas, receitas, gravar):
    registros = registros_da_pri(pd.read_csv(pasta / ARQUIVO_PRI, dtype=str, encoding="utf-8-sig"))
    linhas_d, linhas_r = linhas_do_notion(registros)
    novo_d, novo_r, nd, nr, pulados = mesclar_notion(despesas, receitas, linhas_d, linhas_r)
    antes = len(assinatura(despesas)) + len(assinatura(receitas))
    print(f"Contas da casa: {antes} linhas hoje -> {nd} despesas + {nr} receitas "
          f"({pulados} total(is) de cartão já detalhado(s) pela fatura).")
    if nd + nr == 0 or nd + nr < antes * QUEDA_MAXIMA:
        print("ERRO: o arquivo da Pri veio vazio ou pela metade. Nada foi alterado.")
        return 1
    for tabela, atual, novo in (("despesas", despesas, novo_d), ("receitas", receitas, novo_r)):
        if assinatura(atual) == assinatura(novo):
            print(f"  {tabela}: nada mudou.")
        elif not gravar:
            print(f"  {tabela}: mudaria (simulação).")
        elif utils.salvar_parquet(tabela, novo):
            print(f"  {tabela}: gravado.")
        else:
            print(f"ERRO: {tabela} não foi gravada (a planilha mudou no meio ou falhou). Rode de novo.")
            return 1
    return 0


def enviar(pasta, despesas, receitas, gravar):
    compras = compras_do_cartao(despesas, receitas, utils._ler_gsheet("fechamentos_fatura"))
    if compras.empty:
        print("ERRO: nenhuma compra do cartão. Nada foi enviado.")
        return 1
    print(f"Cartão: {len(compras)} compras, de {compras['data'].min()} a {compras['data'].max()}.")
    if gravar:
        print("  enviado." if gravar_csv(compras, pasta / ARQUIVO_CARTAO) else "  nada mudou.")
    return 0


def main():
    ap = argparse.ArgumentParser(description="Troca com o Financeiro Chaves.")
    ap.add_argument("--pasta", default=os.environ.get("TROCA_PRI", ""))
    ap.add_argument("--receber", action="store_true")
    ap.add_argument("--enviar", action="store_true")
    ap.add_argument("--log", help="escreve o resultado neste arquivo (tarefa agendada, sem janela)")
    a = ap.parse_args()
    if a.log:
        log = Path(a.log)
        grande = log.exists() and log.stat().st_size > 200_000
        sys.stdout = sys.stderr = open(log, "w" if grande else "a", encoding="utf-8", buffering=1)
        print(f"--- {datetime.now():%Y-%m-%d %H:%M}")
    if not a.pasta or not Path(a.pasta).is_dir():
        print("A pasta da Pri não está acessível (PC dela desligado ou fora da rede?). Nada foi alterado.")
        return 2
    if not utils._usar_gsheets():
        print("ERRO: credenciais do Google Sheets ausentes.")
        return 1
    pasta, simular = Path(a.pasta), not (a.receber or a.enviar)
    despesas, receitas = utils._ler_gsheet("despesas"), utils._ler_gsheet("receitas")
    codigo = 0
    if a.enviar or simular:
        codigo = enviar(pasta, despesas, receitas, a.enviar)
    if a.receber or simular:
        try:
            codigo = receber(pasta, despesas, receitas, a.receber) or codigo
        except (OSError, ValueError) as e:
            print(f"ERRO ao ler o arquivo da Pri: {e}. Nada foi alterado.")
            codigo = 1
    return codigo


if __name__ == "__main__":
    sys.exit(main())
