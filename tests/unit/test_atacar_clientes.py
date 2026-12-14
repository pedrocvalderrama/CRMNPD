"""Testes unitarios da tela e servico Atacar Clientes."""

from __future__ import annotations

import sqlite3
from datetime import date

from crm_npd.services.atacar_clientes import listar_clientes_para_atacar


def _criar_banco_teste() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE vendors (
            id INTEGER PRIMARY KEY,
            codigo TEXT,
            nome TEXT,
            tipo TEXT
        );
        CREATE TABLE customers (
            id INTEGER PRIMARY KEY,
            codigo TEXT,
            nome TEXT,
            fantasia TEXT,
            cidade TEXT,
            uf TEXT
        );
        CREATE TABLE customer_identity_rules (
            customer_id INTEGER PRIMARY KEY,
            identity_key TEXT,
            identity_nome TEXT,
            matriz_customer_id INTEGER
        );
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
            tipo_item_ref TEXT,
            situacao_pedido TEXT,
            pedido_cancelado INTEGER DEFAULT 0,
            condicao_entrega TEXT,
            entrega_pedido TEXT,
            origem_ref TEXT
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
    conn.execute("INSERT INTO vendors (id, codigo, nome, tipo) VALUES (1, '001', 'Amanda', 'Interno')")
    conn.execute("INSERT INTO vendors (id, codigo, nome, tipo) VALUES (2, '002', 'Joseane', 'Interno')")
    conn.execute("INSERT INTO vendors (id, codigo, nome, tipo) VALUES (3, 'SITE', 'SITE', 'Site')")
    return conn


def test_pedidos_mesmo_dia_contam_como_uma_compra_e_consolidam_itens() -> None:
    """Pedidos programados tirados no mesmo dia devem ser 1 compra e usar dia diferente na penultima."""
    conn = _criar_banco_teste()
    conn.execute("INSERT INTO customers (id, codigo, nome, fantasia, cidade, uf) VALUES (10, 'C10', 'O FORNAO LTDA', 'O FORNAO', 'Curitiba', 'PR')")

    # Penultima compra: 2026-01-01 (90 dias antes da ultima)
    conn.execute("""
        INSERT INTO orders (pedido, data_emissao, cliente_id, vendor_id, valor, valor_item_ref, quantidade, preco_ref, produto_ref, medida_ref, grupo_ref, papel_ref, situacao_pedido)
        VALUES ('1000', '2026-01-01', 10, 1, 1000.0, 1000.0, 2000, 0.50, 'CARTUCHO FORNAO 31X33X18', '31X33X18', 'CARTUCHOS', 'BAGKRAFT 80G', 'Faturado')
    """)
    # Ultima compra: 3 pedidos programados no mesmo dia (2026-04-01)
    for num, qtd, val, ent in [
        ("2001", 1000, 600.0, "2026-05-01"),
        ("2002", 1500, 900.0, "2026-06-01"),
        ("2003", 500, 300.0, "2026-07-01"),
    ]:
        conn.execute("""
            INSERT INTO orders (pedido, data_emissao, cliente_id, vendor_id, valor, valor_item_ref, quantidade, preco_ref, produto_ref, medida_ref, grupo_ref, papel_ref, situacao_pedido, entrega_pedido)
            VALUES (?, '2026-04-01', 10, 1, ?, ?, ?, 0.60, 'CARTUCHO FORNAO 31X33X18', '31X33X18', 'CARTUCHOS', 'BAGKRAFT 80G', 'Faturado', ?)
        """, (num, val, val, qtd, ent))
    conn.commit()

    # Hoje = 2026-10-20 -> 202 dias sem comprar (entra em 6-12m)
    res = listar_clientes_para_atacar(conn, vendor_id=1, hoje=date(2026, 10, 20))

    assert len(res["tabela_6m"]) == 1
    assert len(res["tabela_12m"]) == 0
    cli = res["tabela_6m"][0]

    assert cli["cliente_nome"] == "O FORNAO"
    assert cli["ultima_data"] == date(2026, 4, 1)
    assert cli["penultima_data"] == date(2026, 1, 1)
    assert cli["intervalo_dias"] == 90  # 2026-04-01 - 2026-01-01 (nao 0!)
    assert cli["dias_sem_comprar"] == 202
    assert cli["saldo_recompra"] == 112  # 202 - 90
    assert cli["recompra_status"] == "atingido"
    assert cli["pedido_programado"] is True
    assert cli["qtd_pedidos_mesmo_dia"] == 3
    assert cli["ultima_entrega_programada"] == date(2026, 7, 1)
    assert cli["total_compras_distintas"] == 2

    # Os 3 pedidos do mesmo produto no mesmo dia devem ser consolidados em 1 item
    assert len(cli["itens"]) == 1
    it = cli["itens"][0]
    assert it["quantidade"] == 3000.0
    assert it["valor_unitario"] == 0.60
    assert it["valor_total"] == 1800.0
    assert it["qtd_pedidos_item"] == 3


def test_faixas_6m_12m_e_ordenacao_por_ciclo_de_recompra() -> None:
    """Verifica separacao 6-12m / 12m+ e ordenacao: atingidos > proximos > no prazo > 1a compra."""
    conn = _criar_banco_teste()
    hoje = date(2026, 11, 1)

    clientes_def = [
        (1, "RECENTE"),       # 60d -> fora das duas tabelas
        (2, "ATRASADO_LEVE"), # 200d sem comprar, intervalo 180d -> saldo +20
        (3, "ATRASADO_FORTE"),# 210d sem comprar, intervalo 60d  -> saldo +150 (1o lugar)
        (4, "PROXIMO"),       # 190d sem comprar, intervalo 205d -> saldo -15
        (5, "NO_PRAZO"),      # 195d sem comprar, intervalo 300d -> saldo -105
        (6, "COMPRA_UNICA"),  # 250d sem comprar, sem penultima  -> ultimo da tabela 6m
        (7, "INATIVO_12M"),   # 400d sem comprar, intervalo 120d -> tabela 12m
    ]
    for cid, nome in clientes_def:
        conn.execute("INSERT INTO customers (id, codigo, nome, fantasia) VALUES (?, ?, ?, ?)", (cid, f"C{cid}", nome, nome))

    def _add(cid: int, dt_iso: str, ped: str, val: float = 500.0):
        conn.execute("""
            INSERT INTO orders (pedido, data_emissao, cliente_id, vendor_id, valor, valor_item_ref, quantidade, preco_ref, produto_ref, situacao_pedido)
            VALUES (?, ?, ?, 1, ?, ?, 500, 1.0, 'SACOLA TESTE', 'Faturado')
        """, (ped, dt_iso, cid, val, val))

    # 1: recente (2026-09-02 = 60d)
    _add(1, "2026-09-02", "P1")
    # 2: 200d (2026-04-15), penult 180d antes (2025-10-17) -> saldo +20
    _add(2, "2025-10-17", "P2A")
    _add(2, "2026-04-15", "P2B")
    # 3: 210d (2026-04-05), penult 60d antes (2026-02-04) -> saldo +150
    _add(3, "2026-02-04", "P3A")
    _add(3, "2026-04-05", "P3B")
    # 4: 190d (2026-04-25), penult 205d antes (2025-10-02) -> saldo -15
    _add(4, "2025-10-02", "P4A")
    _add(4, "2026-04-25", "P4B")
    # 5: 195d (2026-04-20), penult 300d antes (2025-06-24) -> saldo -105
    _add(5, "2025-06-24", "P5A")
    _add(5, "2026-04-20", "P5B")
    # 6: 250d (2026-02-24), compra unica
    _add(6, "2026-02-24", "P6A")
    # 7: 400d (2025-09-27), penult 120d antes (2025-05-30) -> 12m+
    _add(7, "2025-05-30", "P7A")
    _add(7, "2025-09-27", "P7B")
    conn.commit()

    res = listar_clientes_para_atacar(conn, vendor_id=1, hoje=hoje)

    nomes_6m = [c["cliente_nome"] for c in res["tabela_6m"]]
    nomes_12m = [c["cliente_nome"] for c in res["tabela_12m"]]

    assert nomes_6m == [
        "ATRASADO_FORTE",
        "ATRASADO_LEVE",
        "PROXIMO",
        "NO_PRAZO",
        "COMPRA_UNICA",
    ]
    assert nomes_12m == ["INATIVO_12M"]
    assert res["resumo"]["total_6m"] == 5
    assert res["resumo"]["total_12m"] == 1
    assert res["resumo"]["atingidos_6m"] == 2
    assert res["resumo"]["atingidos_12m"] == 1
    assert res["resumo"]["total_atingidos"] == 3


def test_ignora_cancelados_cliches_datas_futuras_e_respeita_faturado_com_flag() -> None:
    """Cancela apenas situacao_pedido='Cancelado', ignora cliche/data futura e respeita Faturado com pedido_cancelado=1."""
    conn = _criar_banco_teste()
    hoje = date(2026, 11, 1)
    conn.execute("INSERT INTO customers (id, codigo, nome, fantasia) VALUES (1, 'C1', 'CLI FATURADO RECENTE', 'CLI FATURADO RECENTE')")
    conn.execute("INSERT INTO customers (id, codigo, nome, fantasia) VALUES (2, 'C2', 'CLI SO CLICHE RECENTE', 'CLI SO CLICHE RECENTE')")

    # Cliente 1: teve pedido antigo + pedido recente Faturado com pedido_cancelado=1 -> NAO deve aparecer como inativo!
    conn.execute("""
        INSERT INTO orders (pedido, data_emissao, cliente_id, vendor_id, valor, quantidade, preco_ref, produto_ref, situacao_pedido, pedido_cancelado)
        VALUES ('A1', '2025-01-01', 1, 1, 500.0, 500, 1.0, 'SACOLA', 'Faturado', 0)
    """)
    conn.execute("""
        INSERT INTO orders (pedido, data_emissao, cliente_id, vendor_id, valor, quantidade, preco_ref, produto_ref, situacao_pedido, pedido_cancelado)
        VALUES ('A2', '2026-10-01', 1, 1, 800.0, 800, 1.0, 'SACOLA', 'Faturado', 1)
    """)

    # Cliente 2: pedido normal ha 200d + pedido cancelado recente + cliche recente + data futura absurda -> deve aparecer na 6m pela data normal!
    conn.execute("""
        INSERT INTO orders (pedido, data_emissao, cliente_id, vendor_id, valor, quantidade, preco_ref, produto_ref, grupo_ref, situacao_pedido, pedido_cancelado)
        VALUES ('B1', '2026-04-10', 2, 1, 900.0, 900, 1.0, 'SACOLA NORMAL', 'SACOLAS PERSONALIZADAS', 'Faturado', 0)
    """)
    conn.execute("""
        INSERT INTO orders (pedido, data_emissao, cliente_id, vendor_id, valor, quantidade, preco_ref, produto_ref, grupo_ref, situacao_pedido, pedido_cancelado)
        VALUES ('B2', '2026-10-15', 2, 1, 1000.0, 1000, 1.0, 'SACOLA CANCELADA', 'SACOLAS PERSONALIZADAS', 'Cancelado', 1)
    """)
    conn.execute("""
        INSERT INTO orders (pedido, data_emissao, cliente_id, vendor_id, valor, quantidade, preco_ref, produto_ref, grupo_ref, situacao_pedido, pedido_cancelado)
        VALUES ('B3', '2026-10-20', 2, 1, 150.0, 1, 150.0, 'CLICHE', 'CLICHES', 'Faturado', 0)
    """)
    conn.execute("""
        INSERT INTO orders (pedido, data_emissao, cliente_id, vendor_id, valor, quantidade, preco_ref, produto_ref, grupo_ref, situacao_pedido, pedido_cancelado)
        VALUES ('B4', '3110-10-31', 2, 1, 500.0, 500, 1.0, 'SACOLA FUTURA', 'SACOLAS PERSONALIZADAS', 'Faturado', 0)
    """)
    conn.commit()

    res = listar_clientes_para_atacar(conn, vendor_id=1, hoje=hoje)
    assert [c["cliente_nome"] for c in res["tabela_6m"]] == ["CLI SO CLICHE RECENTE"]
    assert res["tabela_6m"][0]["ultima_data"] == date(2026, 4, 10)
    assert len(res["tabela_12m"]) == 0


def test_rota_atacar_clientes_menu_vendedora_e_renderizacao() -> None:
    """Verifica que a tela renderiza para vendedora e aparece em Minha rotina abaixo de Minha Visao."""
    from crm_npd import legacy_monolith as m
    from crm_npd.bootstrap import create_app

    app = create_app()
    app.config["TESTING"] = True
    client = app.test_client()

    with m.conectar() as conn:
        user_row = conn.execute(
            "SELECT id, nome, role, vendor_codigo FROM users WHERE role NOT IN ('admin', 'gestor') LIMIT 1"
        ).fetchone()
        admin_row = conn.execute(
            "SELECT id, nome, role FROM users WHERE role = 'admin' LIMIT 1"
        ).fetchone()

    if user_row is not None:
        with client.session_transaction() as sess:
            sess["user_id"] = int(user_row["id"])
        resp = client.get("/atacar-clientes?equipe=INTERNO")
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert "Atacar Clientes" in html
        # Inicia mostrando apenas a tabela de 6 meses
        assert "Clientes sem comprar há 6 meses" in html
        assert "Clientes sem comprar há 12 meses" not in html
        assert "Mostrar Bloqueados" in html
        assert "Mostrar Inativos" in html
        # Padrao: bloqueados desmarcado (link ativa bloqueados=1) e inativos marcado (link desativa inativos=0)
        assert "bloqueados=1" in html
        assert "inativos=0" in html
        assert 'class="form-select desempenho-multi" name="equipe"' in html
        assert 'class="form-select desempenho-multi" name="vendedor"' in html
        assert "faixa=12m" in html
        # Verifica ordem no menu Minha rotina: Minha Visao -> Atacar Clientes -> Oportunidades
        pos_visao = html.find("Minha Visão")
        pos_atacar_menu = html.find("Atacar Clientes", pos_visao)
        pos_oport = html.find("Oportunidades", pos_visao)
        assert pos_visao != -1 and pos_atacar_menu != -1 and pos_oport != -1
        assert pos_visao < pos_atacar_menu < pos_oport

        # Ao alternar para 12+ meses, mostra apenas a tabela de 12 meses preservando filtros
        resp_12m = client.get("/atacar-clientes?faixa=12m&equipe=INTERNO")
        assert resp_12m.status_code == 200
        html_12m = resp_12m.get_data(as_text=True)
        assert "Clientes sem comprar há 12 meses" in html_12m
        assert "Clientes sem comprar há 6 meses" not in html_12m
        assert '<input type="hidden" name="faixa" value="12m">' in html_12m
        assert "faixa=6m" in html_12m and "equipe=INTERNO" in html_12m

    if admin_row is not None:
        with client.session_transaction() as sess:
            sess["user_id"] = int(admin_row["id"])
        resp = client.get("/atacar-clientes?uf=PR&uf=SC&grupo=SACOLAS+PERSONALIZADAS")
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert "Filtros adicionais" in html
        assert 'class="form-select desempenho-multi" name="vendedor"' in html
        assert 'class="form-select desempenho-multi" name="equipe"' in html
        assert "Exportar Excel" in html
        assert "/atacar-clientes/exportar.xlsx" in html
        assert "uf=PR" in html and "uf=SC" in html

        # Testa exportacao Excel com filtros multiplos
        resp_xlsx = client.get("/atacar-clientes/exportar.xlsx?uf=PR")
        assert resp_xlsx.status_code == 200
        assert "spreadsheetml" in (resp_xlsx.content_type or "")
        import io
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(resp_xlsx.data))
        assert wb.sheetnames == ["Resumo", "6 a 12 meses", "12+ meses"]

    if user_row is not None:
        with client.session_transaction() as sess:
            sess["user_id"] = int(user_row["id"])
        resp_xlsx_v = client.get("/atacar-clientes/exportar.xlsx")
        assert resp_xlsx_v.status_code == 200
        assert "spreadsheetml" in (resp_xlsx_v.content_type or "")
        import io
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(resp_xlsx_v.data))
        assert wb.sheetnames == ["Resumo", "6 a 12 meses", "12+ meses"]


def test_filtros_adicionais_multiplos_e_linhas_excel() -> None:
    """Verifica filtros multiplos (grupo, formato, papel, uf, cidade, equipe, vendedor) e geracao de linhas Excel."""
    from crm_npd.services.atacar_clientes import EXCEL_HEADERS_ATACAR, linhas_excel_atacar_clientes

    conn = _criar_banco_teste()
    hoje = date(2026, 11, 1)

    conn.execute("INSERT INTO customers (id, codigo, nome, fantasia, cidade, uf) VALUES (1, 'C1', 'ALPHA', 'ALPHA', 'Curitiba', 'PR')")
    conn.execute("INSERT INTO customers (id, codigo, nome, fantasia, cidade, uf) VALUES (2, 'C2', 'BETA', 'BETA', 'Florianopolis', 'SC')")
    conn.execute("INSERT INTO customers (id, codigo, nome, fantasia, cidade, uf) VALUES (3, 'C3', 'GAMMA', 'GAMMA', 'Sao Paulo', 'SP')")

    conn.execute("""
        INSERT INTO orders (pedido, data_emissao, cliente_id, vendor_id, valor, valor_item_ref, quantidade, preco_ref, produto_ref, medida_ref, grupo_ref, papel_ref, situacao_pedido)
        VALUES ('P1', '2026-04-01', 1, 1, 1000.0, 1000.0, 1000, 1.0, 'SACOLA ALPHA', '32X30X12', 'SACOLAS PERSONALIZADAS', 'RECIKRAFT', 'Faturado')
    """)
    conn.execute("""
        INSERT INTO orders (pedido, data_emissao, cliente_id, vendor_id, valor, valor_item_ref, quantidade, preco_ref, produto_ref, medida_ref, grupo_ref, papel_ref, situacao_pedido)
        VALUES ('P2', '2026-04-05', 2, 2, 2000.0, 2000.0, 2000, 1.0, 'CARTUCHO BETA', '22X30X12', 'CARTUCHOS PERSONALIZADOS', 'BAGKRAFT', 'Faturado')
    """)
    conn.execute("""
        INSERT INTO orders (pedido, data_emissao, cliente_id, vendor_id, valor, valor_item_ref, quantidade, preco_ref, produto_ref, medida_ref, grupo_ref, papel_ref, situacao_pedido)
        VALUES ('P3', '2025-05-01', 3, 1, 3000.0, 3000.0, 3000, 1.0, 'SACOLA GAMMA', '32X30X12', 'SACOLAS PERSONALIZADAS', 'RECIKRAFT', 'Faturado')
    """)
    conn.commit()

    # Filtro multiplo de UF (PR + SP) e formato com espacos (32 x 30 x 12)
    res = listar_clientes_para_atacar(
        conn,
        vendor_id=None,
        hoje=hoje,
        filtros={"uf": ["PR", "SP"], "formato": ["32 x 30 x 12"], "papel": ["RECIKRAFT"]},
    )
    assert [c["cliente_nome"] for c in res["tabela_6m"]] == ["ALPHA"]
    assert [c["cliente_nome"] for c in res["tabela_12m"]] == ["GAMMA"]
    # Opcoes devem conter todas as UFs elegiveis antes do filtro extra
    assert set(res["opcoes"]["ufs"]) == {"PR", "SC", "SP"}

    # Filtro por vendedor (Joseane)
    res_v = listar_clientes_para_atacar(conn, vendor_id=None, hoje=hoje, filtros={"vendedor": ["Joseane"]})
    assert [c["cliente_nome"] for c in res_v["tabela_6m"]] == ["BETA"]
    assert res_v["tabela_12m"] == []

    # Linhas Excel tem exatamente o mesmo numero de colunas do cabecalho
    linhas = linhas_excel_atacar_clientes(res["tabela_6m"])
    assert len(linhas) == 1
    assert len(linhas[0]) == len(EXCEL_HEADERS_ATACAR)
    assert linhas[0][0] == "ALPHA"
    assert linhas[0][6] == "Ativo"
    assert linhas[0][16] == "SACOLAS PERSONALIZADAS"
    assert linhas[0][17] == "SACOLA ALPHA"
    assert linhas[0][21] == 1.0
    assert linhas[0][22] == 1000.0


def test_filtros_bloqueados_inativos_e_sincronizacao_entidade() -> None:
    """Verifica sincronizacao de ENTIDADE_001 (BLOQUEIO/ATIVO) e os 4 estados dos botoes."""
    from crm_npd.sync.etl import sincronizar_status_entidades

    conn = _criar_banco_teste()
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("INSERT INTO customers (id, codigo, nome, fantasia) VALUES (1, '00001', 'NORMAL', 'NORMAL')")
    conn.execute("INSERT INTO customers (id, codigo, nome, fantasia) VALUES (2, '00002', 'SO_INATIVO', 'SO_INATIVO')")
    conn.execute("INSERT INTO customers (id, codigo, nome, fantasia) VALUES (3, '00003', 'BLOQ_ATIVO', 'BLOQ_ATIVO')")
    conn.execute("INSERT INTO customers (id, codigo, nome, fantasia) VALUES (4, '4', 'BLOQ_INATIVO', 'BLOQ_INATIVO')")

    for cid in (1, 2, 3, 4):
        conn.execute("""
            INSERT INTO orders (pedido, data_emissao, cliente_id, vendor_id, valor, valor_item_ref, quantidade, preco_ref, produto_ref, situacao_pedido)
            VALUES (?, '2026-04-01', ?, 1, 500.0, 500.0, 500, 1.0, 'SACOLA', 'Faturado')
        """, (f"P{cid}", cid))
    conn.commit()

    atualizadas = sincronizar_status_entidades(
        conn,
        rows=[
            {"CODCLI": "00001", "BLOQUEIO": "N", "ATIVO": "S"},
            {"CODCLI": "00002", "BLOQUEIO": "N", "ATIVO": "N"},
            {"CODCLI": "00003", "BLOQUEIO": "S", "ATIVO": "S"},
            {"CODCLI": "00004", "BLOQUEIO": "S", "ATIVO": "N"},
        ],
    )
    conn.commit()
    assert atualizadas == 3  # 2, 3 e 4 mudam em relacao ao default (bloqueado=0, ativo_sisplan=1)

    hoje = date(2026, 11, 1)

    # 1) Padrao: mostrar_bloqueados=False, mostrar_inativos=True -> mostra NORMAL e SO_INATIVO; oculta ambos bloqueados
    r_padrao = listar_clientes_para_atacar(conn, vendor_id=1, hoje=hoje)
    assert {c["cliente_nome"] for c in r_padrao["tabela_6m"]} == {"NORMAL", "SO_INATIVO"}

    # 2) Desmarcando Mostrar Inativos -> mostra apenas NORMAL
    r_sem_inat = listar_clientes_para_atacar(conn, vendor_id=1, hoje=hoje, mostrar_bloqueados=False, mostrar_inativos=False)
    assert {c["cliente_nome"] for c in r_sem_inat["tabela_6m"]} == {"NORMAL"}

    # 3) Marcando Mostrar Bloqueados (com Inativos marcado) -> mostra todos os 4
    r_todos = listar_clientes_para_atacar(conn, vendor_id=1, hoje=hoje, mostrar_bloqueados=True, mostrar_inativos=True)
    assert {c["cliente_nome"] for c in r_todos["tabela_6m"]} == {"NORMAL", "SO_INATIVO", "BLOQ_ATIVO", "BLOQ_INATIVO"}

    # 4) Marcando Mostrar Bloqueados e desmarcando Mostrar Inativos -> mostra apenas os ativos (NORMAL e BLOQ_ATIVO)
    r_bloq_ativos = listar_clientes_para_atacar(conn, vendor_id=1, hoje=hoje, mostrar_bloqueados=True, mostrar_inativos=False)
    assert {c["cliente_nome"] for c in r_bloq_ativos["tabela_6m"]} == {"NORMAL", "BLOQ_ATIVO"}
