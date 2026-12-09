import pandas as pd
import pytest

from notion_import import linhas_do_notion, mesclar_notion
from troca_pri import assinatura, compras_do_cartao, gravar_csv, registros_da_pri


def _pri(**troca):
    base = {"data": "2026-12-10", "descricao": "Condomínio", "valor": "-100.50", "tipo": "Despesa",
            "categoria": "Condomínio", "conta": "BB", "status": "pago"}
    return {**base, **troca}


def test_arquivo_da_pri_entra_como_o_notion_entrava():
    df = pd.DataFrame([_pri(), _pri(descricao="Salário", valor="900", tipo="Receita", status="pendente", conta=None),
                       _pri(descricao="Cartão C6 Bru", valor="-50", categoria="Cartões", conta="C6 BRU")])
    d, r = linhas_do_notion(registros_da_pri(df))
    assert (d[0]["valor"], d[0]["categoria"], d[0]["status"], d[0]["forma_pagamento"]) == (
        100.5, "🏢 Condomínio", "Pago", "BB")
    assert (r[0]["valor"], r[0]["status"]) == (900.0, "A Receber")
    # com a fatura importada, o total do cartão sai; a compra do banco e a lançada à mão ficam
    atual = pd.DataFrame([
        {"id": "1", "data": "2026-12-01", "descricao": "Loja", "categoria": "X", "valor": 50, "banco": "C6 BRU",
         "forma_pagamento": "💳 Crédito", "status": "Pago", "fonte": "C6 Bank"},
        {"id": "2", "data": "2026-12-02", "descricao": "Pão", "categoria": "X", "valor": 5, "banco": "",
         "forma_pagamento": "📱 PIX", "status": "Pago", "fonte": "Semanal"}])
    novo, _, nd, nr, pulados = mesclar_notion(atual, pd.DataFrame(), d, r)
    assert (nd, nr, pulados) == (1, 1, 1) and {"1", "2"} <= set(novo["id"])
    # ler o mesmo arquivo de novo não conta como mudança
    d2, r2 = linhas_do_notion(registros_da_pri(df))
    assert assinatura(novo) == assinatura(mesclar_notion(novo, pd.DataFrame(), d2, r2)[0])


@pytest.mark.parametrize("troca", [{"data": "10/12/2026"}, {"valor": "abc"}, {"status": "?"},
                                   {"tipo": "Outro"}, {"descricao": ""}])
def test_linha_fora_do_combinado_para_tudo(troca):
    with pytest.raises(ValueError):
        registros_da_pri(pd.DataFrame([_pri(), _pri(**troca)]))


def test_vale_o_tipo_e_nao_o_sinal():
    d, r = linhas_do_notion(registros_da_pri(pd.DataFrame([_pri(valor="100")])))
    assert d[0]["valor"] == 100.0 and r == []


def test_agendado_ainda_nao_foi_pago():
    d, _ = linhas_do_notion(registros_da_pri(pd.DataFrame([_pri(status="agendado")])))
    assert d[0]["status"] == "A Pagar"


def test_compras_do_cartao():
    c = {"categoria": "X", "banco": "C6 BRU", "forma_pagamento": "💳 Crédito", "observacao": "", "data_compra": ""}
    despesas = pd.DataFrame([
        {**c, "id": "1", "data": "2026-11-01", "descricao": "Loja", "valor": "30.00", "fonte": "C6 Bank",
         "observacao": "Compra em 20/10/2026", "data_compra": "20/10/2026", "parcela": "2/3"},
        {**c, "id": "2", "data": "2026-10-20", "descricao": "Loja à mão", "valor": "30.00", "fonte": "Semanal"},
        {**c, "id": "3", "data": "2026-11-15", "descricao": "Nova", "valor": "8.00", "fonte": "Semanal"},
        {**c, "id": "4", "data": "2026-11-15", "descricao": "Pix", "valor": "9.00", "fonte": "Semanal",
         "forma_pagamento": "📱 PIX", "banco": ""},
        {**c, "id": "5", "data": "2026-11-05", "descricao": "Conta", "valor": "7.00", "fonte": "Notion", "banco": ""},
    ])
    receitas = pd.DataFrame([{"data": "2026-11-01", "descricao": "Reembolso - Loja", "categoria": "R", "valor": "5.00",
                              "observacao": "Reembolso 22/10/2026", "fonte": "C6 Bank"}])
    x = compras_do_cartao(despesas, receitas)
    assert list(zip(x["data"], x["descricao"], x["valor"], x["fatura"], x["situacao"])) == [
        ("2026-10-20", "Loja", 30.0, "2026-11", "importada"),          # a lançada à mão já virou a do banco
        ("2026-10-22", "Reembolso - Loja", -5.0, "2026-11", "importada"),
        ("2026-11-15", "Nova", 8.0, "2026-12", "aberta")]


def test_grava_de_uma_vez_e_so_quando_muda(tmp_path):
    df = pd.DataFrame([{"descricao": "Pão", "valor": 1.5}])
    destino = tmp_path / "cartao.csv"
    assert gravar_csv(df, destino) and not gravar_csv(df, destino)
    assert destino.read_text(encoding="utf-8") == "descricao,valor\nPão,1.50\n"
    assert [p.name for p in tmp_path.iterdir()] == ["cartao.csv"]
