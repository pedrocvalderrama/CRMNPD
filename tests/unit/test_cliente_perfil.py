"""Testes unitarios da tela Perfil do Cliente (/cliente/<id>) e sincronizacao cadastral."""

from __future__ import annotations

import sqlite3
from datetime import date

from crm_npd.services.cliente_perfil import (
    formatar_condicao_pagamento,
    obter_dados_cadastrais_cliente,
    obter_serie_recompra_mensal,
    obter_ultima_compra_detalhada,
)
from crm_npd.sync.etl import sincronizar_pagamentos_pedidos, sincronizar_status_entidades


def test_formatar_condicao_pagamento() -> None:
    assert formatar_condicao_pagamento("0") == "À vista"
    assert formatar_condicao_pagamento("00") == "À vista"
    assert formatar_condicao_pagamento("28") == "28 dias"
    assert formatar_condicao_pagamento("30 45 60") == "30 / 45 / 60 dias"
    assert formatar_condicao_pagamento("30 60 90 120150180") == "30 / 60 / 90 / 120 / 150 / 180 dias"
    assert formatar_condicao_pagamento("") == ""


def test_sincronizacao_cadastro_pagamento_e_consultas_perfil() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE vendors (id INTEGER PRIMARY KEY, nome TEXT, tipo TEXT);
        CREATE TABLE customers (id INTEGER PRIMARY KEY, codigo TEXT, nome TEXT, fantasia TEXT);
        CREATE TABLE orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pedido TEXT,
            data_emissao TEXT,
            cliente_id INTEGER,
            vendor_id INTEGER,
            valor REAL,
            valor_item_ref REAL,
            quantidade REAL,
            preco_ref REAL,
            produto_ref TEXT,
            medida_ref TEXT,
            grupo_ref TEXT,
            papel_ref TEXT,
            condicao_entrega TEXT,
            entrega_pedido TEXT,
            situacao_pedido TEXT,
            pedido_cancelado INTEGER DEFAULT 0
        );
        CREATE TABLE invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            numero TEXT,
            data_emissao TEXT,
            cliente_id INTEGER,
            vendor_id INTEGER,
            valor REAL
        );
    """)
    conn.execute("INSERT INTO vendors (id, nome, tipo) VALUES (1, 'Amanda', 'Interno')")
    conn.execute("INSERT INTO customers (id, codigo, nome, fantasia) VALUES (10, '14083', 'ESPACO PEROLA', 'ESPACO PEROLA')")

    conn.execute("""
        INSERT INTO orders (pedido, data_emissao, cliente_id, vendor_id, valor, valor_item_ref, quantidade, preco_ref, produto_ref, medida_ref, grupo_ref, papel_ref, condicao_entrega, situacao_pedido)
        VALUES ('23388', '2026-10-21', 10, 1, 1500.0, 1500.0, 1000, 1.50, 'SACOLA ESPACO PEROLA 22X30X12', '22X30X12', 'SACOLAS PERSONALIZADAS', 'BAGKRAFT', '02 - EM ATE 20 DIAS UTEIS', 'Faturado')
    """)
    conn.execute("""
        INSERT INTO orders (pedido, data_emissao, cliente_id, vendor_id, valor, valor_item_ref, quantidade, preco_ref, produto_ref, medida_ref, grupo_ref, papel_ref, condicao_entrega, situacao_pedido)
        VALUES ('23389', '2026-10-21', 10, 1, 750.0, 750.0, 500, 1.50, 'SACOLA ESPACO PEROLA 22X30X12', '22X30X12', 'SACOLAS PERSONALIZADAS', 'BAGKRAFT', '02 - EM ATE 20 DIAS UTEIS', 'Faturado')
    """)
    conn.execute("INSERT INTO invoices (numero, data_emissao, cliente_id, vendor_id, valor) VALUES ('NF1', '2025-09-10', 10, 1, 1200.0)")
    conn.execute("INSERT INTO invoices (numero, data_emissao, cliente_id, vendor_id, valor) VALUES ('NF2', '2025-09-25', 10, 1, 800.0)")
    conn.execute("INSERT INTO invoices (numero, data_emissao, cliente_id, vendor_id, valor) VALUES ('NF3', '2026-03-15', 10, 1, 1600.0)")
    conn.execute("INSERT INTO invoices (numero, data_emissao, cliente_id, vendor_id, valor) VALUES ('NF4', '2026-10-28', 10, 1, 2250.0)")
    conn.commit()

    sincronizar_status_entidades(
        conn,
        rows=[{
            "CODCLI": "14083",
            "BLOQUEIO": "N",
            "ATIVO": "S",
            "CNPJ": "17.601.995/0001-49",
            "IE": "256957347",
            "RAZAO_SOCIAL": "MCD BIJOUX COMERCIO DE BIJUTERIAS LTDA",
            "ENDERECO": "RUA VISCONDE DE TAUNAY",
            "NUMERO": "170",
            "COMPLEMENTO": "SALA 2",
            "BAIRRO": "CENTRO",
            "CEP": "89280171",
            "CIDADE": "SAO BENTO DO SUL",
            "UF": "SC",
            "DDD_FONE": "47",
            "TELEFONE": "99863441",
            "EMAIL": "contato@espacoperola.com.br",
        }],
        contatos_rows=[{
            "CODCLI": "14083",
            "NOME": "MICHELE",
            "FONE": "47 99908-1449",
            "TIPO": "Compras",
        }],
    )
    sincronizar_pagamentos_pedidos(
        conn,
        rows=[
            {"PEDIDO": "23388", "FORMA_PAGAMENTO": "BOLETO", "CONDICAO_PAGAMENTO": "30 45 60", "COMPRADOR": "MICHELE"},
            {"PEDIDO": "23389", "FORMA_PAGAMENTO": "BOLETO", "CONDICAO_PAGAMENTO": "30 45 60", "COMPRADOR": "MICHELE"},
        ],
    )
    conn.commit()

    cad = obter_dados_cadastrais_cliente(conn, 10, [10])
    assert cad["cnpj"] == "17.601.995/0001-49"
    assert cad["ie"] == "256957347"
    assert cad["razao_social"] == "MCD BIJOUX COMERCIO DE BIJUTERIAS LTDA"
    assert "RUA VISCONDE DE TAUNAY, 170" in cad["endereco"]
    assert "SAO BENTO DO SUL/SC" in cad["endereco"]
    assert "89280-171" in cad["endereco"]
    assert cad["telefone"] == "(47) 99863441"
    assert cad["email"] == "contato@espacoperola.com.br"
    assert cad["contato"] == "MICHELE (47 99908-1449)"

    ult = obter_ultima_compra_detalhada(conn, [10], hoje=date(2026, 11, 1))
    assert ult is not None
    assert ult["valor_total"] == 2250.0
    assert ult["data_fmt"] == "21/10/2026"
    assert ult["dias"] == 11
    assert ult["forma_pagamento"] == "BOLETO"
    assert ult["condicao_pagamento"] == "30 / 45 / 60 dias"
    assert ult["pedido_programado"] is True
    assert ult["qtd_pedidos"] == 2
    assert len(ult["itens"]) == 1
    assert ult["itens"][0]["quantidade"] == 1500.0
    assert ult["itens"][0]["valor_unitario"] == 1.50

    labels, values = obter_serie_recompra_mensal(conn, [10], hoje=date(2026, 11, 1))
    assert labels == ["Set\n2025", "Mar\n2026", "Out\n2026"]
    assert values == [2000.0, 1600.0, 2250.0]


def test_rota_cliente_360_layout_limpo() -> None:
    """Verifica que /cliente/<id> mostra dados cadastrais, status no topo, itens/pagamento e remove cards antigos."""
    from crm_npd import legacy_monolith as m
    from crm_npd.bootstrap import create_app

    app = create_app()
    app.config["TESTING"] = True
    client = app.test_client()

    with m.conectar() as conn:
        admin = conn.execute("SELECT id FROM users WHERE role = 'admin' LIMIT 1").fetchone()
        cli = conn.execute("SELECT DISTINCT cliente_id FROM orders WHERE cliente_id IS NOT NULL LIMIT 1").fetchone()

    if admin and cli:
        with client.session_transaction() as sess:
            sess["user_id"] = int(admin["id"])
        resp = client.get(f"/cliente/{int(cli['cliente_id'])}")
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)

        # Novo card de Dados do Cliente
        assert "Dados do Cliente" in html
        assert "Razão Social" in html
        assert "CNPJ" in html
        assert "Inscrição Estadual (IE)" in html
        assert "Endereço" in html
        assert "Telefone" in html
        assert "E-mail" in html
        assert "Contato" in html

        # Status no topo e remocao dos cards antigos + Impacto na Meta
        assert "Status:" in html
        assert "Impacto na Meta" not in html
        assert "Projeção (Mês)" not in html
        assert "Fat. (Ciclo Atual)" not in html

        # Ultima compra com forma/condicao de pagamento e itens
        assert "Forma de pagamento" in html
        assert "Condição de pagamento" in html
        assert "Itens da última compra" in html
        assert "Compras agrupadas por mês e ano" in html
