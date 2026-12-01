"""Página pronta que o link do QR da SEFAZ-PE devolve desde 30/11/2026 (antes vinha o XML).

Página fictícia no mesmo formato da real (repo público: nunca salvar página de nota de verdade).
"""
import pytest

import cupom_fiscal
from cupom_fiscal import NotaPendente, NotaSemItens, _decodificar, ler_cupom, ler_pagina_qr

CHAVE = "26" + "2" * 42
LINK = f"http://nfce.sefaz.pe.gov.br/nfce-web/consultarNFCe?p={CHAVE}|2|1|3|ABCDEF"
OFFLINE = "26261000000000000000650010000000019" + "0" * 9


def _item(nome, qtd, un, unit, total):
    return (f'<tr><td valign="top"><span class="txtTit">{nome}</span><span class="RCod">(Código: 1)</span>'
            f'<p style="margin: 0;"><span class="Rqtd"><strong>Qtde.: </strong>{qtd}</span>'
            f'<span class="RUN"><strong>UN: </strong>{un}</span>'
            f'<span class="RvlUnit"><strong>Vl. Unit.: </strong>{unit}</span></p></td>'
            f'<td class="txtTit noWrap" valign="top" align="right"> Vl. Total '
            f'<p style="margin: 0;"><span class="valor">{total}</span></p></td></tr>')


def pagina(itens, pagar, forma="Cartão de Crédito"):
    chave = " ".join(CHAVE[i:i + 4] for i in range(0, 44, 4))
    return (
        '<!DOCTYPE html SYSTEM "about:legacy-compat"><html class="ui-mobile"><head><meta charset="utf-8"></head>'
        '<body><div data-role="page"><div data-role="content"><div id="conteudo">'
        '<div class="txtCenter"><div class="txtTopo" id="u20">PADARIA FICTICIA LTDA</div>'
        '<div class="text"> CNPJ: 00.000.000/0001-91</div><div class="text">RUA X , 1 , RECIFE , PE</div></div>'
        f'<table data-filter="true" id="tabResult"><tbody>{"".join(itens)}</tbody></table>'
        '<div class="txtRight" id="totalNota"><div id="linhaTotal"><label>Qtd. total de itens:</label>'
        f'<span class="totalNumb">{len(itens)}</span></div><div class="linhaShade" id="linhaTotal">'
        f'<label>Valor a pagar R$:</label><span class="totalNumb txtMax">{pagar}</span></div>'
        '<div id="linhaForma"><label>Forma de pagamento:</label><span class="totalNumb txtTitR">Valor pago R$:</span>'
        f'</div><div id="linhaTotal"><label class="tx">{forma}</label><span class="totalNumb">{pagar}</span></div>'
        '</div></div><div class="txtCenter" id="infos"><ul><li><strong> EMISSÃO NORMAL </strong><br><br>'
        '<strong>Número: </strong>1<strong> Série: </strong>4<strong> Data de Emissão: </strong>'
        '30/11/2026 18:37:15 - Via Consumidor <br></li></ul><ul><li> Consulte pela Chave de Acesso em '
        'http://nfce.sefaz.pe.gov.br/nfce-web/consultarNFCe <br><br><strong>Chave de acesso:</strong><br>'
        f'{chave}</li></ul></div></div></div></body></html>')


def aviso(texto):
    return ('<!DOCTYPE html SYSTEM "about:legacy-compat"><html><body><div data-role="page">'
            f'<div class="avisoErro"> {texto} </div><p id="rodape">Data/Hora da Consulta: 01/12/2026</p>'
            '</div></body></html>')


ITENS = [_item("PAO FRANCES", "0,53", "KG", "19,9", "10,55"), _item("BISCOITO PINGO DOCE", "0,3", "KG", "32,9", "9,87"),
         _item("CERV DEVASSA LT 473ML", "2", "UN", "4,49", "8,98")]


def test_le_a_pagina_pronta_do_qr():
    nota = ler_pagina_qr(pagina(ITENS, "29,40"))
    assert nota["chave"] == CHAVE and nota["data"] == "2026-11-30" and nota["total"] == 29.40
    assert nota["estabelecimento"] == "PADARIA FICTICIA LTDA" and nota["cnpj"] == "00000000000191"
    assert nota["forma_pagamento"] == "💳 Crédito"
    itens = nota["itens"]
    assert itens["descricao"].tolist() == ["PAO FRANCES", "BISCOITO PINGO DOCE", "CERV DEVASSA LT 473ML"]
    assert itens["quantidade"].tolist() == [0.53, 0.3, 2.0] and itens["unidade"].tolist() == ["KG", "KG", "UN"]
    assert itens["valor"].tolist() == [10.55, 9.87, 8.98] and itens["ncm"].tolist() == ["", "", ""]


def test_desconto_no_fim_da_compra_e_rateado():
    nota = ler_pagina_qr(pagina(ITENS, "28,40"))          # itens somam 29,40; pagou 28,40
    assert round(nota["itens"]["valor"].sum(), 2) == 28.40 and nota["desconto"] == 1.00


def test_ler_cupom_usa_a_pagina_e_continua_lendo_xml(monkeypatch):
    monkeypatch.setattr(cupom_fiscal, "baixar_xml", lambda link: pagina(ITENS, "29,40"))
    assert ler_cupom(LINK)["total"] == 29.40


def test_paginas_de_erro_da_sefaz(monkeypatch):
    monkeypatch.setattr(cupom_fiscal, "baixar_xml", lambda link: aviso("Nota não se encontra na base"))
    with pytest.raises(NotaPendente):                                # nota normal que a SEFAZ ainda não liberou
        ler_cupom(LINK)
    monkeypatch.setattr(cupom_fiscal, "baixar_xml", lambda link: aviso("QR Code Inválido"))
    with pytest.raises(NotaSemItens):                                # offline já transmitida
        ler_cupom(f"http://nfce.sefaz.pe.gov.br/nfce/consulta?p={OFFLINE}|2|1|14|56.61|BC41")
    with pytest.raises(ValueError, match="QR Code Inválido") as erro:  # nota normal: erro comum, com o aviso
        ler_cupom(LINK)
    assert not isinstance(erro.value, NotaPendente)


def test_pagina_com_utf8_e_latin1_misturados():
    assert _decodificar("ELETRÔNICA ".encode("utf-8") + "Código".encode("latin-1")) == "ELETRÔNICA Código"
