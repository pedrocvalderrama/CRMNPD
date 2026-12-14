from __future__ import annotations
import sqlite3
from .db import ensure_column


def _safe_index(conn: sqlite3.Connection, sql: str) -> None:
    try:
        conn.execute(sql)
    except sqlite3.OperationalError:
        pass


def apply_safe_migrations(conn: sqlite3.Connection) -> None:
    ensure_column(conn, "tasks", "identity_key TEXT")
    ensure_column(conn, "tasks", "identity_nome TEXT")
    ensure_column(conn, "tasks", "cliente_nome_cache TEXT")

    ensure_column(conn, "invoices", "pedido TEXT")
    ensure_column(conn, "invoices", "quantidade REAL")
    ensure_column(conn, "invoices", "produto TEXT")
    ensure_column(conn, "invoices", "formato TEXT")
    ensure_column(conn, "invoices", "medida_ref TEXT")
    ensure_column(conn, "invoices", "cliente_nome_ref TEXT")
    ensure_column(conn, "invoices", "vendor_nome_ref TEXT")
    ensure_column(conn, "invoices", "dedupe_key TEXT")
    ensure_column(conn, "invoices", "is_jit INTEGER NOT NULL DEFAULT 0")
    ensure_column(conn, "invoices", "rede_nome TEXT")
    ensure_column(conn, "invoices", "rede_key TEXT")
    ensure_column(conn, "invoices", "comissionavel INTEGER NOT NULL DEFAULT 1")
    ensure_column(conn, "invoices", "valor_frete REAL DEFAULT 0")

    ensure_column(conn, "orders", "condicao_entrega TEXT")
    ensure_column(conn, "orders", "is_jit INTEGER NOT NULL DEFAULT 0")
    ensure_column(conn, "orders", "rede_nome TEXT")
    ensure_column(conn, "orders", "rede_key TEXT")
    ensure_column(conn, "orders", "medida_ref TEXT")
    ensure_column(conn, "orders", "cliente_nome_ref TEXT")
    ensure_column(conn, "orders", "vendor_nome_ref TEXT")
    ensure_column(conn, "orders", "dedupe_key TEXT")
    ensure_column(conn, "orders", "situacao_pedido TEXT")
    ensure_column(conn, "orders", "motivo_pedido TEXT")
    ensure_column(conn, "orders", "desc_motivo_pedido TEXT")
    ensure_column(conn, "orders", "pedido_cancelado INTEGER NOT NULL DEFAULT 0")
    ensure_column(conn, "orders", "entrega_pedido TEXT")
    ensure_column(conn, "orders", "produto_codigo_ref TEXT")
    ensure_column(conn, "orders", "produto_ref TEXT")
    ensure_column(conn, "orders", "observacao_ref TEXT")
    ensure_column(conn, "orders", "origem_ref TEXT")
    ensure_column(conn, "orders", "forma_pagamento TEXT")
    ensure_column(conn, "orders", "condicao_pagamento TEXT")
    ensure_column(conn, "orders", "comprador_ref TEXT")
    ensure_column(conn, "invoices", "origem_ref TEXT")

    # Campos do relatório 104 usados na visão detalhada do orçamento.
    # São aditivos: não alteram a lógica existente de pedidos, ciclo, metas ou faturamento.
    ensure_column(conn, "orcamentos", "quantidade REAL DEFAULT 0")
    ensure_column(conn, "orcamentos", "valor_base REAL DEFAULT 0")
    ensure_column(conn, "orcamentos", "observacao TEXT")
    ensure_column(conn, "orcamentos", "obs TEXT")
    ensure_column(conn, "orcamentos", "data_prev TEXT")
    ensure_column(conn, "orcamentos", "data_retorno TEXT")
    ensure_column(conn, "orcamentos", "status_os TEXT")
    ensure_column(conn, "orcamentos", "prospeccao TEXT")
    ensure_column(conn, "orcamentos", "desc_prospeccao TEXT")
    ensure_column(conn, "orcamentos", "funcionario TEXT")
    ensure_column(conn, "orcamentos", "nome_funcionario TEXT")
    ensure_column(conn, "orcamentos", "cliente_codigo TEXT")
    ensure_column(conn, "orcamentos", "cidade TEXT")

    ensure_column(conn, "import_identity_pending", "similarity_score REAL")
    ensure_column(conn, "import_identity_pending", "suggested_identity_key TEXT")
    ensure_column(conn, "import_identity_pending", "acao_sugerida TEXT")
    ensure_column(conn, "import_identity_pending", "review_notes TEXT")

    ensure_column(conn, "vendors", "performance_ativo INTEGER NOT NULL DEFAULT 0")
    ensure_column(conn, "vendors", "inativado_em TEXT")
    ensure_column(conn, "vendors", "inativado_motivo TEXT")
    ensure_column(conn, "vendors", "reativado_em TEXT")

    ensure_column(conn, "customers", "bloqueado INTEGER NOT NULL DEFAULT 0")
    ensure_column(conn, "customers", "ativo_sisplan INTEGER NOT NULL DEFAULT 1")
    ensure_column(conn, "customers", "cnpj TEXT")
    ensure_column(conn, "customers", "ie TEXT")
    ensure_column(conn, "customers", "razao_social TEXT")
    ensure_column(conn, "customers", "endereco TEXT")
    ensure_column(conn, "customers", "telefone TEXT")
    ensure_column(conn, "customers", "email TEXT")
    ensure_column(conn, "customers", "contato TEXT")

    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_tasks_vendor_status ON tasks(vendor_id, status)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_tasks_cliente_id ON tasks(cliente_id)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_tasks_identity_key ON tasks(identity_key)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_task_history_task_created ON task_history(task_id, created_at DESC)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_orders_cliente_data ON orders(cliente_id, data_emissao)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_orders_vendor_data ON orders(vendor_id, data_emissao)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_orders_rede_key ON orders(rede_key)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_orders_is_jit ON orders(is_jit)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_invoices_cliente_data ON invoices(cliente_id, data_emissao)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_invoices_vendor_data ON invoices(vendor_id, data_emissao)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_invoices_rede_key ON invoices(rede_key)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_identity_rules_identity ON customer_identity_rules(identity_key)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_identity_rules_matriz ON customer_identity_rules(matriz_customer_id)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_identity_rules_tipo ON customer_identity_rules(tipo_vinculo)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_pending_status_import ON import_identity_pending(status, import_id)")

    # Índices extras para acelerar telas pesadas: tarefas, diagnóstico, vendedor e buscas por cliente/pedido.
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_orders_entrega_pedido ON orders(entrega_pedido)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_orders_pedido ON orders(pedido)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_orders_data ON orders(data_emissao)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_orders_cancelado ON orders(pedido_cancelado)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_orders_origem_data ON orders(origem_ref, data_emissao)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_invoices_origem_data ON invoices(origem_ref, data_emissao)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_invoices_pedido ON invoices(pedido)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_invoices_data ON invoices(data_emissao)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_tasks_status_updated ON tasks(status, updated_at)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_customers_fantasia ON customers(fantasia)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_customers_nome ON customers(nome)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_customers_codigo ON customers(codigo)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_vendors_nome ON vendors(nome)")
    # CRM 4.1 - acelera orçamento/oportunidades e filtros por período/status/vendedor.
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_orc_data_status ON orcamentos(data_inicio, desc_status)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_orc_data_vendedor_nome ON orcamentos(data_inicio, vendedor_nome)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_orc_data_pedido ON orcamentos(data_inicio, pedido_id)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_orc_pedido_id ON orcamentos(pedido_id)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_orc_vendedor_codigo ON orcamentos(vendedor_id)")

    # Trava física contra duplicação futura. Linhas legítimas repetidas dos CSVs
    # recebem sufixo OCC:n no importador, portanto dedupe_key deve ser sempre única.
    _safe_index(conn, "CREATE UNIQUE INDEX IF NOT EXISTS ux_orders_dedupe_key ON orders(dedupe_key) WHERE dedupe_key IS NOT NULL AND TRIM(dedupe_key)<>''")
    _safe_index(conn, "CREATE UNIQUE INDEX IF NOT EXISTS ux_invoices_dedupe_key ON invoices(dedupe_key) WHERE dedupe_key IS NOT NULL AND TRIM(dedupe_key)<>''")
    _safe_index(conn, "CREATE UNIQUE INDEX IF NOT EXISTS ux_liquidez_dedupe_key ON liquidez(dedupe_key) WHERE dedupe_key IS NOT NULL AND TRIM(dedupe_key)<>''")
    _safe_index(conn, "CREATE UNIQUE INDEX IF NOT EXISTS ux_orcamentos_dedupe_key ON orcamentos(dedupe_key) WHERE dedupe_key IS NOT NULL AND TRIM(dedupe_key)<>''")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS ciclos_faturamento(
            periodo TEXT PRIMARY KEY,
            dia_fechamento INTEGER NOT NULL DEFAULT 24,
            updated_at TEXT NOT NULL
        )
    """)

    # CRM 4.0 - Leads, oportunidades e atividades comerciais.
    # Tabelas independentes para não alterar as regras consolidadas de pedidos/faturamento.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS crm_leads(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            empresa TEXT,
            telefone TEXT,
            email TEXT,
            origem TEXT,
            vendor_id INTEGER,
            customer_id INTEGER,
            etapa TEXT NOT NULL DEFAULT 'NOVO',
            temperatura TEXT NOT NULL DEFAULT 'MORNO',
            valor_estimado REAL NOT NULL DEFAULT 0,
            probabilidade INTEGER NOT NULL DEFAULT 10,
            proxima_acao TEXT,
            proxima_acao_em TEXT,
            observacoes TEXT,
            motivo_perda TEXT,
            created_by TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            closed_at TEXT,
            FOREIGN KEY(vendor_id) REFERENCES vendors(id),
            FOREIGN KEY(customer_id) REFERENCES customers(id)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS crm_lead_activities(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lead_id INTEGER NOT NULL,
            tipo TEXT NOT NULL DEFAULT 'NOTA',
            descricao TEXT NOT NULL,
            agendado_em TEXT,
            concluido INTEGER NOT NULL DEFAULT 0,
            created_by TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(lead_id) REFERENCES crm_leads(id) ON DELETE CASCADE
        )
    """)
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_crm_leads_etapa ON crm_leads(etapa)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_crm_leads_vendor ON crm_leads(vendor_id)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_crm_leads_next_action ON crm_leads(proxima_acao_em)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_crm_leads_updated ON crm_leads(updated_at)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_crm_activity_lead ON crm_lead_activities(lead_id, created_at DESC)")
    _safe_index(conn, "CREATE INDEX IF NOT EXISTS idx_crm_activity_schedule ON crm_lead_activities(concluido, agendado_em)")

    # CRM 4.1 - atualiza a base operacional da IA em bancos que já possuíam os seeds antigos.
    try:
        conn.execute("""
            UPDATE ia_knowledge
               SET resposta='Entre em **Atualizar Sisplan**. Na importação inteligente, selecione de uma vez os CSVs de **PEDIDOS, FATURAMENTO, ORÇAMENTO e LIQUIDEZ**; o CRM identifica cada arquivo automaticamente, importa na ordem correta e reprocessa redes/matrizes uma única vez no final. Se precisar corrigir só PEDIDOS, use a importação avulsa.',
                   palavras_chave='importar pedidos csv sisplan atualizar dados pacote'
             WHERE pergunta='Como importar pedidos?'
        """)
        conn.execute("""
            UPDATE ia_knowledge
               SET resposta='Entre em **Atualizar Sisplan** e, de preferência, selecione os quatro relatórios juntos. O CRM detecta o arquivo de **FATURAMENTO** automaticamente. Para uma correção pontual, use a seção **Importação avulsa**.',
                   palavras_chave='importar faturamento notas invoices csv atualizar sisplan'
             WHERE pergunta='Como importar faturamento?'
        """)
        conn.execute("""
            UPDATE ia_knowledge
               SET resposta='Entre em **Atualizar Sisplan** e selecione os relatórios exportados. O CRM reconhece **LIQUIDEZ** automaticamente; para uma correção isolada, use **Importação avulsa**. A liquidez é usada principalmente em regras financeiras/comerciais já configuradas no CRM.',
                   palavras_chave='importar liquidez comissão externos atualizar sisplan'
             WHERE pergunta='Como importar liquidez?'
        """)
        conn.execute("""
            INSERT INTO ia_knowledge(categoria,pergunta,resposta,permissao,palavras_chave,ativo)
            SELECT 'oportunidades','Como cadastrar um novo lead?',
                   'Você **não precisa cadastrar lead manualmente**. O CRM usa o relatório de **ORÇAMENTOS do Sisplan** como fonte única. Entre em **Oportunidades** para ver os orçamentos transformados em oportunidades e em **Funil** para acompanhar as etapas. Para atualizar, use **Atualizar Sisplan**.',
                   'all','novo lead cadastrar oportunidade sisplan orçamento funil',1
            WHERE NOT EXISTS (SELECT 1 FROM ia_knowledge WHERE pergunta='Como cadastrar um novo lead?')
        """)
        conn.execute("""
            INSERT INTO ia_knowledge(categoria,pergunta,resposta,permissao,palavras_chave,ativo)
            SELECT 'funil','Como funciona o funil comercial?',
                   'O **Funil** é uma visão automática e somente leitura dos status de orçamento do Sisplan. Ele não cria uma base paralela. Se a negociação mudar de fase, atualize o status no Sisplan e depois rode **Atualizar Sisplan** no CRM.',
                   'all','funil etapa orçamento sisplan oportunidade negociação',1
            WHERE NOT EXISTS (SELECT 1 FROM ia_knowledge WHERE pergunta='Como funciona o funil comercial?')
        """)
    except sqlite3.OperationalError:
        pass

    conn.commit()


def _garantir_tabela_versoes(conn: sqlite3.Connection) -> None:
    """Cria o registro de migracoes aplicadas."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            nome TEXT NOT NULL,
            applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)


def _aplicada(conn: sqlite3.Connection, version: int) -> bool:
    """Indica se a versao ja foi registrada."""
    row = conn.execute(
        "SELECT 1 FROM schema_migrations WHERE version = ?", (int(version),)
    ).fetchone()
    return row is not None


def _carimbar(conn: sqlite3.Connection, version: int, nome: str) -> None:
    """Registra uma migracao como aplicada."""
    conn.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, nome) VALUES (?, ?)",
        (int(version), nome),
    )




def _migrar_carteira_site(conn: sqlite3.Connection) -> None:
    """Garante alinhamento do canal SITE: Amanda Bilyk como Interno e pedidos/NFs do Site atribuídos ao SITE."""
    try:
        conn.execute("UPDATE vendors SET tipo='Interno' WHERE UPPER(TRIM(COALESCE(nome,''))) = 'AMANDA IZABEL BILYK'")
        conn.execute("UPDATE vendors SET tipo='Site' WHERE UPPER(TRIM(COALESCE(nome,''))) = 'SITE'")
        site_row = conn.execute("SELECT id FROM vendors WHERE UPPER(TRIM(COALESCE(nome,''))) = 'SITE' ORDER BY id LIMIT 1").fetchone()
        if site_row and site_row[0]:
            site_id = int(site_row[0])
            bilyk_row = conn.execute("SELECT id FROM vendors WHERE UPPER(TRIM(COALESCE(nome,''))) = 'AMANDA IZABEL BILYK' LIMIT 1").fetchone()
            if bilyk_row and bilyk_row[0]:
                bilyk_id = int(bilyk_row[0])
                conn.execute(
                    """
                    UPDATE orders 
                    SET vendor_id = ?, vendor_nome_ref = 'SITE' 
                    WHERE vendor_id = ? AND UPPER(TRIM(COALESCE(origem_ref, ''))) = 'SISPLAN'
                    """,
                    (site_id, bilyk_id),
                )
                conn.execute(
                    """
                    UPDATE invoices 
                    SET vendor_id = ?, vendor_nome_ref = 'SITE' 
                    WHERE vendor_id = ? AND strftime('%Y-%m', data_emissao) >= '2026-03'
                    """,
                    (site_id, bilyk_id),
                )
    except Exception:
        pass

def _unificar_regras_site(conn: sqlite3.Connection) -> None:
    """Unifica regra do canal SITE:
    - Pedidos com representante Site contam sempre para o Site independente do responsavel.
    - Caso o representante nao seja Site, conta para o responsavel.
    - Amanda Bilyk e Ana Beatriz quando nao forem representante Site contam como Interno.
    """
    try:
        # 1. Amanda Bilyk e Ana Beatriz sao do time Interno
        conn.execute("UPDATE vendors SET tipo='Interno' WHERE UPPER(TRIM(COALESCE(nome,''))) IN ('AMANDA IZABEL BILYK', 'ANA BEATRIZ ABDU MENEZES')")
        conn.execute("UPDATE vendors SET tipo='Site' WHERE UPPER(TRIM(COALESCE(nome,''))) = 'SITE'")

        site_row = conn.execute("SELECT id FROM vendors WHERE UPPER(TRIM(COALESCE(nome,''))) = 'SITE' ORDER BY id LIMIT 1").fetchone()
        if site_row and site_row[0]:
            site_id = int(site_row[0])
            # 2. Toda NF cujo pedido associado pertenca ao SITE (representante Site) e atribuida ao SITE
            conn.execute(
                """
                UPDATE invoices
                SET vendor_id = ?, vendor_nome_ref = 'SITE'
                WHERE pedido IN (
                    SELECT DISTINCT pedido FROM orders WHERE vendor_id = ?
                )
                """,
                (site_id, site_id),
            )
            # 3. Qualquer pedido com representante SITE fica com vendor_id = site_id
            conn.execute(
                """
                UPDATE orders
                SET vendor_id = ?, vendor_nome_ref = 'SITE'
                WHERE (
                    UPPER(TRIM(COALESCE(vendor_nome_ref, ''))) = 'SITE'
                    OR UPPER(TRIM(COALESCE(origem_ref, ''))) = 'SITE'
                )
                """,
                (site_id,),
            )
        conn.commit()
    except Exception:
        pass


def _atualizar_qtde_demo_por_pedidos(conn: sqlite3.Connection) -> None:
    """Atualiza a quantidade de registros DEMO em invoices com base nos pedidos reais.

    DEMO vem da tabela financeira RECEBER_001 onde QTDE entrava como 1.
    Esta migracao busca a quantidade fisica real em orders e distribui proporcionalmente
    ao valor de cada parcela do pedido.
    """
    try:
        demos = conn.execute(
            """
            SELECT id, pedido, valor
            FROM invoices
            WHERE (tipo_item_ref = 'DEMO' OR grupo_ref = 'DEMO' OR numero LIKE 'DEMO-%')
              AND pedido IS NOT NULL AND TRIM(pedido) <> ''
            """
        ).fetchall()
        if not demos:
            return

        from collections import defaultdict
        by_ped = defaultdict(list)
        for d in demos:
            ped = (d["pedido"] or "").strip()
            by_ped[ped].append(d)

        updates = []
        for ped, inv_list in by_ped.items():
            ord_row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(quantidade), 0) AS tot_q,
                    COALESCE(SUM(valor), 0) AS tot_v
                FROM orders
                WHERE TRIM(COALESCE(pedido, '')) = TRIM(?)
                """,
                (ped,),
            ).fetchone()
            tot_q = float(ord_row["tot_q"] or 0.0) if ord_row else 0.0
            tot_v = float(ord_row["tot_v"] or 0.0) if ord_row else 0.0

            if tot_q <= 0:
                continue

            for inv in inv_list:
                v = float(inv["valor"] or 0.0)
                if tot_v > 0 and v > 0:
                    calc_q = round(v * (tot_q / tot_v), 2)
                elif len(inv_list) > 0:
                    calc_q = round(tot_q / len(inv_list), 2)
                else:
                    calc_q = round(tot_q, 2)
                calc_p = round(v / calc_q, 4) if calc_q > 0 else v
                updates.append((calc_q, calc_p, inv["id"]))

        if updates:
            conn.executemany(
                "UPDATE invoices SET quantidade = ?, preco_ref = ? WHERE id = ?",
                updates,
            )
            conn.commit()
    except Exception:
        pass


def aplicar_migracoes(conn: sqlite3.Connection) -> list[int]:
    """Aplica as migracoes pendentes em ordem.

    Bases ja existentes (com tabela ``invoices`` e sem registro de versao) sao
    carimbadas como 1 e 2, sem reexecutar o schema. Bases novas recebem o
    schema via ``init_db`` do monolito (versao 1) e as colunas aditivas
    (versao 2).

    Args:
        conn: Conexao SQLite.

    Returns:
        Lista das versoes aplicadas nesta chamada.
    """
    _garantir_tabela_versoes(conn)
    tabelas = {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    if "invoices" in tabelas and not _aplicada(conn, 1):
        _carimbar(conn, 1, "schema_base")
        _carimbar(conn, 2, "colunas_aditivas")
        conn.commit()

    aplicadas: list[int] = []
    if not _aplicada(conn, 2):
        apply_safe_migrations(conn)
        _carimbar(conn, 2, "colunas_aditivas")
        aplicadas.append(2)
        conn.commit()
    if not _aplicada(conn, 3):
        apply_safe_migrations(conn)
        _carimbar(conn, 3, "relatorios_entrega_vendedores")
        aplicadas.append(3)
        conn.commit()
    if not _aplicada(conn, 4):
        _migrar_carteira_site(conn)
        _carimbar(conn, 4, "alinhamento_carteira_site")
        aplicadas.append(4)
        conn.commit()
    if not _aplicada(conn, 5):
        _unificar_regras_site(conn)
        _carimbar(conn, 5, "unificar_regras_site_amanda_ana_beatriz")
        aplicadas.append(5)
        conn.commit()
    if not _aplicada(conn, 6):
        _atualizar_qtde_demo_por_pedidos(conn)
        _carimbar(conn, 6, "atualizar_qtde_demo_por_pedidos")
        aplicadas.append(6)
        conn.commit()
    if not _aplicada(conn, 7):
        apply_safe_migrations(conn)
        _carimbar(conn, 7, "adicionar_coluna_frete_invoices")
        aplicadas.append(7)
        conn.commit()
    if not _aplicada(conn, 8):
        apply_safe_migrations(conn)
        _carimbar(conn, 8, "adicionar_status_entidade_customers")
        aplicadas.append(8)
        conn.commit()
    if not _aplicada(conn, 9):
        apply_safe_migrations(conn)
        _carimbar(conn, 9, "adicionar_dados_cadastrais_e_pagamento")
        aplicadas.append(9)
        conn.commit()
    return aplicadas
