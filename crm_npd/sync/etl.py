"""Copia SELECT-only do Sisplan para as tabelas de fato do CRM.

Substitui pedidos, faturamento, orcamentos e liquidez. Nao grava no Firebird.
Cadastros do CRM (usuarios, metas, tarefas, identidades manuais) permanecem.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from datetime import date, datetime
from typing import Any

CODIGO_ANFARMA = "05975"
CODIGO_JOSEANE = "12667"
LABEL_JOSEANE = "12667 - JOSEANE VOLINGER DOS SANTOS"

from crm_npd.domain.status_os import rotulo_status_os
from crm_npd.repositories.firebird.conexao import (
    descricao_conexao,
    disponivel,
    executar_select_dicts,
)
from crm_npd.repositories.firebird.consultas import (
    CRM_ENTIDADES_CONTATOS,
    CRM_ENTIDADES_STATUS,
    CRM_FATURAMENTO,
    CRM_FATURAMENTO_DEMO,
    CRM_FATURAMENTO_ENTRADA,
    CRM_LIQUIDEZ,
    CRM_ORCAMENTOS,
    CRM_PEDIDOS,
    CRM_PEDIDOS_PAGAMENTO,
    anexar_and,
    in_trim,
)

logger = logging.getLogger(__name__)


def sincronizar_crm(conn: sqlite3.Connection) -> dict[str, int]:
    """Le o FDB e regrava as quatro tabelas de fato.

    Args:
        conn: Conexao SQLite do CRM (escrita permitida aqui, nao no Firebird).

    Returns:
        Contagem de linhas gravadas por origem.

    Raises:
        RuntimeError: Se o Firebird nao estiver configurado.
    """
    if not disponivel():
        raise RuntimeError(
            "Firebird indisponivel. Configure SISPLAN_HOST / SISPLAN_PORT / "
            "SISPLAN_DATABASE / SISPLAN_PASSWORD no .env (manual de acesso)."
        )

    from crm_npd import legacy_monolith as m

    logger.info("sync.inicio %s", descricao_conexao())
    pedidos = executar_select_dicts(CRM_PEDIDOS)
    faturamento = _ler_faturamento()
    orcamentos = executar_select_dicts(CRM_ORCAMENTOS)
    liquidez = executar_select_dicts(CRM_LIQUIDEZ)
    logger.info(
        "sync.lidos pedidos=%s faturamento=%s orcamentos=%s liquidez=%s",
        len(pedidos), len(faturamento), len(orcamentos), len(liquidez),
    )

    agora = m.now_iso()
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("DELETE FROM orders WHERE UPPER(TRIM(COALESCE(origem_ref, ''))) <> 'HISTORICO'")
    for tabela in ("invoices", "orcamentos", "liquidez"):
        conn.execute(f"DELETE FROM {tabela}")
    try:
        conn.execute(
            "DELETE FROM import_identity_pending WHERE COALESCE(status,'PENDENTE')='PENDENTE'"
        )
    except sqlite3.Error:
        pass

    cache = m.build_import_entity_cache(conn)
    n_ped = _gravar_pedidos(conn, m, pedidos, agora, cache)
    n_fat = _gravar_faturamento(conn, m, faturamento, agora, cache)
    aplicar_carteira_anfarma(conn)
    n_orc = _gravar_orcamentos(conn, m, orcamentos, agora)
    n_liq = _gravar_liquidez(conn, m, liquidez, agora, cache)

    conn.execute(
        "INSERT INTO imports(tipo,arquivo,imported_at,linhas,registros) VALUES(?,?,?,?,?)",
        ("FIREBIRD", descricao_conexao(), agora, n_ped + n_fat + n_orc + n_liq, n_ped + n_fat + n_orc + n_liq),
    )

    m.set_setting(conn, "sisplan_origem", "FIREBIRD")
    m.set_setting(conn, "sisplan_snapshot_synced_at", agora)
    m.set_setting(conn, "sisplan_database", descricao_conexao())
    conn.commit()

    try:
        sincronizar_status_entidades(conn)
        sincronizar_pagamentos_pedidos(conn)
        m.set_setting(conn, "sisplan_perfil_cliente_synced_at", m.now_iso())
        conn.commit()
    except Exception:
        logger.exception("sync.status_entidades falhou (fatos ja gravados)")

    try:
        from crm_npd.sync.cdc import alinhar_checkpoint_ao_sisplan

        alinhar_checkpoint_ao_sisplan(conn)
        conn.commit()
    except Exception:
        logger.exception("cdc.checkpoint nao alinhado apos sync; o ouvinte faz cold start")

    try:
        m.repair_generic_customer_names(conn)
        m.sync_identity_rules_from_jit_history(conn)
        m.refresh_repurchase_tasks_after_sisplan(conn, actor_name="Sistema")
        conn.commit()
    except Exception:
        logger.exception("sync.pos falhou (fatos ja gravados)")

    lidas = {
        "pedidos": n_ped,
        "faturamento": n_fat,
        "orcamentos": n_orc,
        "liquidez": n_liq,
    }
    logger.info("sync.fim %s", lidas)
    return lidas


def _ler_faturamento() -> list[dict]:
    """Fonte A (NF saida) + B (devolucao entrada) + C (DEMO), sem frete nem cliche."""
    saida = executar_select_dicts(CRM_FATURAMENTO)
    entrada = executar_select_dicts(CRM_FATURAMENTO_ENTRADA)
    demo = executar_select_dicts(CRM_FATURAMENTO_DEMO)
    logger.info(
        "sync.faturamento.fontes saida=%s entrada_dev=%s demo=%s",
        len(saida), len(entrada), len(demo),
    )
    return saida + entrada + demo


def sincronizar_faturamento(conn: sqlite3.Connection) -> int:
    """Apaga e regrava so a tabela invoices, pelas regras do manual de faturamento."""
    if not disponivel():
        raise RuntimeError(
            "Firebird indisponivel. Configure SISPLAN_HOST / SISPLAN_PORT / "
            "SISPLAN_DATABASE / SISPLAN_PASSWORD no .env (manual de acesso)."
        )

    from crm_npd import legacy_monolith as m

    logger.info("sync.faturamento.inicio %s", descricao_conexao())
    rows = _ler_faturamento()
    agora = m.now_iso()
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("DELETE FROM invoices")
    cache = m.build_import_entity_cache(conn)
    n_fat = _gravar_faturamento(conn, m, rows, agora, cache)
    aplicar_carteira_anfarma(conn)
    m.set_setting(conn, "sisplan_snapshot_synced_at", agora)
    conn.commit()
    logger.info("sync.faturamento.fim %s", n_fat)
    return n_fat


def preencher_historico_frete_cliche(conn: sqlite3.Connection, fb_conn: Any = None) -> dict[str, int]:
    """Preenche valor_frete em faturas existentes e insere clichês passados do Sisplan."""
    if not disponivel() and fb_conn is None:
        raise RuntimeError("Firebird indisponivel. Verifique conexao no .env.")

    from crm_npd import legacy_monolith as m
    from crm_npd.migrations import aplicar_migracoes

    aplicar_migracoes(conn)
    rows = _ler_faturamento()
    agora = m.now_iso()
    cache = m.build_import_entity_cache(conn)

    fretes_para_atualizar = []
    cliches_para_inserir = []

    for r in rows:
        v_frete = _num(r.get("VALOR_FRETE"))
        grupo = _txt(r.get("GRUPO"))
        prod = _txt(r.get("DESCRICAO"))
        is_cliche = ("CLICHE" in grupo.upper() or "CLICHÊ" in grupo.upper() or
                     "CLICHE" in prod.upper() or "CLICHÊ" in prod.upper())
        if is_cliche:
            cliches_para_inserir.append(r)
        elif v_frete != 0:
            fat = _txt(r.get("FATURA"))
            ped = _txt(r.get("PEDIDO"))
            cod = _txt(r.get("CODIGO"))
            fretes_para_atualizar.append((v_frete, fat, ped, cod))

    conn.execute("BEGIN IMMEDIATE")
    atualizados = 0
    if fretes_para_atualizar:
        for v_frete, fat, ped, cod in fretes_para_atualizar:
            cur = conn.execute(
                """
                UPDATE invoices
                SET valor_frete = ?
                WHERE TRIM(COALESCE(numero, '')) = TRIM(?)
                  AND (TRIM(COALESCE(pedido, '')) = TRIM(?) OR ? = '')
                """,
                (v_frete, fat, ped, ped),
            )
            atualizados += int(cur.rowcount or 0)

    n_cliches = 0
    if cliches_para_inserir:
        conn.execute("DELETE FROM invoices WHERE UPPER(COALESCE(grupo_ref, '')) LIKE '%CLICHE%' OR UPPER(COALESCE(tipo_item_ref, '')) = 'CLICHE'")
        n_cliches = _gravar_faturamento(conn, m, cliches_para_inserir, agora, cache)

    conn.commit()
    logger.info("sync.preencher_historico_frete_cliche fretes_atualizados=%s cliches_gravados=%s", atualizados, n_cliches)
    return {"fretes_atualizados": atualizados, "cliches_gravados": n_cliches}


def sincronizar_pedidos(conn: sqlite3.Connection) -> int:
    """Apaga e regrava so a tabela orders, pelas regras do manual de pedidos."""
    if not disponivel():
        raise RuntimeError(
            "Firebird indisponivel. Configure SISPLAN_HOST / SISPLAN_PORT / "
            "SISPLAN_DATABASE / SISPLAN_PASSWORD no .env (manual de acesso)."
        )

    from crm_npd import legacy_monolith as m

    logger.info("sync.pedidos.inicio %s", descricao_conexao())
    pedidos = executar_select_dicts(CRM_PEDIDOS)
    agora = m.now_iso()
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("DELETE FROM orders WHERE UPPER(TRIM(COALESCE(origem_ref, ''))) <> 'HISTORICO'")
    cache = m.build_import_entity_cache(conn)
    n_ped = _gravar_pedidos(conn, m, pedidos, agora, cache, origem_ref="SISPLAN")
    aplicar_carteira_anfarma(conn)
    m.set_setting(conn, "sisplan_snapshot_synced_at", agora)
    conn.commit()
    logger.info("sync.pedidos.fim %s", n_ped)
    return n_ped


def sincronizar_periodo(conn: sqlite3.Connection, inicio: date, fim: date) -> dict[str, int]:
    """Mantido por compatibilidade: a carga oficial ignora o recorte e le o FDB."""
    return sincronizar_crm(conn)


def _data(valor: Any) -> str | None:
    if valor is None:
        return None
    if isinstance(valor, datetime):
        texto = valor.date().isoformat()
    elif isinstance(valor, date):
        texto = valor.isoformat()
    else:
        texto = str(valor).strip()[:10]
    if len(texto) < 10 or texto < "1901-01-01":
        return None
    return texto


def _num(valor: Any) -> float:
    if valor is None or valor == "":
        return 0.0
    try:
        return float(valor)
    except (TypeError, ValueError):
        return 0.0


def _txt(valor: Any) -> str:
    return str(valor or "").strip()


def _rede_key(codigo: str) -> str:
    codigo = (codigo or "").strip()
    return f"GRUPO:{codigo}" if codigo else ""


def eh_responsavel_anfarma(texto: str | None) -> bool:
    """True se o responsavel e a Associacao Nacional (codigo 05975)."""
    bruto = _txt(texto).upper()
    if not bruto:
        return False
    match = re.match(r"^(\d+)", bruto)
    if match and match.group(1).lstrip("0").zfill(5) == CODIGO_ANFARMA:
        return True
    return "ASSOCIACAO NACIONAL DE FARMACEUTICOS" in bruto


def carteira_do_responsavel(texto: str | None) -> str:
    """ANFARMA (05975) entra na carteira da Joseane (12667)."""
    origem = _txt(texto)
    if eh_responsavel_anfarma(origem):
        return LABEL_JOSEANE
    return origem


def vendedor_pedido(row: dict) -> str:
    """Pedidos entram na carteira do RESPONSAVEL, nao do representante."""
    return (
        _txt(row.get("RESPONSAVEL"))
        or _txt(row.get("RESPONSAVEL_NOME"))
        or _txt(row.get("REP_NOME"))
    )


def vendedor_faturamento(row: dict) -> str:
    """NF entra na carteira do RESPONSAVEL do pedido, nao do representante da nota."""
    return vendedor_pedido(row)


def aplicar_carteira_anfarma(conn: sqlite3.Connection) -> int:
    """Move pedidos e NFs do codigo 05975 para a Joseane, sem apagar a origem."""
    from crm_npd import legacy_monolith as m
    from crm_npd.db import table_exists

    has_orders = table_exists(conn, "orders")
    has_invoices = table_exists(conn, "invoices")

    joseane_id = m.upsert_vendor(conn, LABEL_JOSEANE)
    if not joseane_id:
        return 0
    anfarma_ids = [
        int(row["id"])
        for row in conn.execute(
            "SELECT id FROM vendors WHERE TRIM(COALESCE(codigo,''))=?",
            (CODIGO_ANFARMA,),
        ).fetchall()
    ]
    movidos = 0
    if anfarma_ids:
        marks = ",".join("?" for _ in anfarma_ids)
        if has_orders:
            movidos += conn.execute(
                f"""
                UPDATE orders SET vendor_id=?
                WHERE vendor_id IN ({marks})
                  AND UPPER(TRIM(COALESCE(origem_ref, ''))) <> 'HISTORICO'
                """,
                (joseane_id, *anfarma_ids),
            ).rowcount
        if has_invoices:
            movidos += conn.execute(
                f"UPDATE invoices SET vendor_id=? WHERE vendor_id IN ({marks})",
                (joseane_id, *anfarma_ids),
            ).rowcount
    like = "%ASSOCIACAO NACIONAL DE FARMACEUTICOS%"
    if has_orders:
        movidos += conn.execute(
            """
            UPDATE orders SET vendor_id=?
            WHERE vendor_id <> ?
              AND UPPER(COALESCE(vendor_nome_ref,'')) LIKE ?
              AND UPPER(TRIM(COALESCE(origem_ref, ''))) <> 'HISTORICO'
            """,
            (joseane_id, joseane_id, like),
        ).rowcount
    if has_invoices:
        movidos += conn.execute(
            """
            UPDATE invoices SET vendor_id=?
            WHERE vendor_id <> ?
              AND UPPER(COALESCE(vendor_nome_ref,'')) LIKE ?
            """,
            (joseane_id, joseane_id, like),
        ).rowcount
    return int(movidos or 0)


def _gravar_pedidos(conn, m, rows: list[dict], agora: str, cache: dict, origem_ref: str = "SISPLAN") -> int:
    from crm_npd.config import HISTORICO_CORTE
    corte = (HISTORICO_CORTE or "").strip()
    inserts = []
    for row in rows:
        pedido = _txt(row.get("PEDIDO"))
        if not pedido:
            continue
        data_emissao = _data(row.get("DT_EMISSAO"))
        if origem_ref == "SISPLAN" and corte and data_emissao and data_emissao < corte:
            continue
        codigo = _txt(row.get("CODCLI"))
        fantasia = _txt(row.get("FANTASIA")) or _txt(row.get("CLI_NOME"))
        vendor_nome = vendedor_pedido(row)
        rep = _txt(row.get("REP_NOME")) or _txt(row.get("REPRESENTATE")) or _txt(row.get("REPRESENTANTE")) or _txt(row.get("CODREP"))
        if "SITE" in rep.upper() or rep.strip() == "00022":
            vendor_nome = "SITE"
        vendor_id = m.upsert_vendor(conn, carteira_do_responsavel(vendor_nome), cache=cache)
        qtde = _num(row.get("QTDE"))
        preco = _num(row.get("PRECO"))
        valor_item = _num(row.get("VALOR_ITEM"))
        medida = _txt(row.get("MEDIDA"))
        grupo = _txt(row.get("GRUPO"))
        tipo_item = _txt(row.get("TIPO_ITEM_PEDIDO")) or _txt(row.get("TIPO_ITEM"))
        papel = _txt(row.get("PAPEL"))
        condicao = _txt(row.get("CONDICAO_ENTREGA"))
        situacao = _txt(row.get("SITUACAO"))
        motivo = _txt(row.get("MOTIVO"))
        desc_motivo = _txt(row.get("DESC_MOTIVO"))
        cancelado = 1 if situacao.upper() == "CANCELADO" else 0
        if row.get("DT_CANC") and _data(row.get("DT_CANC")):
            cancelado = 1
        if m.texto_indica_cancelamento_py(situacao, motivo, desc_motivo):
            cancelado = 1
        is_jit = 1 if "98 - JIT" in condicao.upper() else 0
        cliente_id = m.upsert_customer(conn, fantasia, fantasia, codigo_hint=codigo, cache=cache)
        cidade = _txt(row.get("CIDADE"))
        uf = _txt(row.get("UF")).upper()
        if cliente_id and (cidade or uf):
            try:
                conn.execute(
                    """
                    UPDATE customers
                    SET cidade = CASE WHEN TRIM(COALESCE(?, '')) <> '' THEN ? ELSE cidade END,
                        uf = CASE WHEN TRIM(COALESCE(?, '')) <> '' THEN ? ELSE uf END
                    WHERE id = ?
                    """,
                    (cidade, cidade, uf, uf, int(cliente_id)),
                )
            except Exception:
                pass
        dedupe = m.build_dedupe_key(
            "PEDIDOS", medida, data_emissao or "", valor_item, pedido, codigo, vendor_nome,
            extra_refs=[_txt(row.get("CODIGO")), _txt(row.get("ORDEM"))],
        )
        entrega = _data(row.get("ENTREGA_PEDIDO"))
        produto_codigo = _txt(row.get("CODIGO"))
        produto_ref = _txt(row.get("PRODUTO_REF")) or _txt(row.get("DESCRICAO"))
        observacao = _txt(row.get("OBS"))
        forma_pagamento = _txt(row.get("FORMA_PAGAMENTO"))
        condicao_pagamento = _txt(row.get("CONDICAO_PAGAMENTO"))
        comprador_ref = _txt(row.get("COMPRADOR"))
        inserts.append((
            None, pedido, data_emissao, cliente_id, vendor_id, valor_item, qtde, None, agora,
            medida or None, fantasia or None, vendor_nome or None, dedupe,
            condicao or None, is_jit, grupo or None, tipo_item or None, papel or None, preco, valor_item,
            situacao or None, motivo or None, desc_motivo or None, cancelado,
            entrega, produto_codigo or None, produto_ref or None, observacao or None,
            cidade or None, uf or None, origem_ref,
            forma_pagamento or None, condicao_pagamento or None, comprador_ref or None,
        ))
    if inserts:
        try:
            cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(orders)").fetchall()}
            if "cidade" not in cols:
                conn.execute("ALTER TABLE orders ADD COLUMN cidade TEXT")
            if "uf" not in cols:
                conn.execute("ALTER TABLE orders ADD COLUMN uf TEXT")
            if "origem_ref" not in cols:
                conn.execute("ALTER TABLE orders ADD COLUMN origem_ref TEXT")
            if "forma_pagamento" not in cols:
                conn.execute("ALTER TABLE orders ADD COLUMN forma_pagamento TEXT")
            if "condicao_pagamento" not in cols:
                conn.execute("ALTER TABLE orders ADD COLUMN condicao_pagamento TEXT")
            if "comprador_ref" not in cols:
                conn.execute("ALTER TABLE orders ADD COLUMN comprador_ref TEXT")
        except Exception:
            pass
        conn.executemany(
            """
            INSERT INTO orders(
                import_id, pedido, data_emissao, cliente_id, vendor_id,
                valor, quantidade, raw_json, created_at,
                medida_ref, cliente_nome_ref, vendor_nome_ref, dedupe_key,
                condicao_entrega, is_jit, grupo_ref, tipo_item_ref, papel_ref, preco_ref, valor_item_ref,
                situacao_pedido, motivo_pedido, desc_motivo_pedido, pedido_cancelado,
                entrega_pedido, produto_codigo_ref, produto_ref, observacao_ref,
                cidade, uf, origem_ref,
                forma_pagamento, condicao_pagamento, comprador_ref
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            inserts,
        )
    return len(inserts)


def _lookup_vendor_pedido(conn, pedido: str, cache_pedidos: dict) -> tuple[int | None, str]:
    """Vendor_id e nome ja gravados no pedido (responsavel)."""
    pedido = (pedido or "").strip()
    if not pedido:
        return None, ""
    if pedido not in cache_pedidos:
        row = conn.execute(
            """
            SELECT vendor_id, COALESCE(vendor_nome_ref, '') AS nome
            FROM orders
            WHERE TRIM(COALESCE(pedido, '')) = TRIM(?)
            ORDER BY id ASC
            LIMIT 1
            """,
            (pedido,),
        ).fetchone()
        cache_pedidos[pedido] = (
            (int(row["vendor_id"]) if row and row["vendor_id"] else None),
            (row["nome"] or "").strip() if row else "",
        )
    return cache_pedidos[pedido]


def _lookup_totais_pedido(conn, pedido: str, cache_pedidos_totais: dict) -> tuple[float, float]:
    """Soma quantidade e valor total dos itens do pedido na tabela orders."""
    pedido = (pedido or "").strip()
    if not pedido:
        return 0.0, 0.0
    if pedido not in cache_pedidos_totais:
        row = conn.execute(
            """
            SELECT
                COALESCE(SUM(quantidade), 0) AS tot_q,
                COALESCE(SUM(valor), 0) AS tot_v
            FROM orders
            WHERE TRIM(COALESCE(pedido, '')) = TRIM(?)
            """,
            (pedido,),
        ).fetchone()
        cache_pedidos_totais[pedido] = (
            float(row["tot_q"] or 0.0) if row else 0.0,
            float(row["tot_v"] or 0.0) if row else 0.0,
        )
    return cache_pedidos_totais[pedido]


def _gravar_faturamento(conn, m, rows: list[dict], agora: str, cache: dict) -> int:
    inserts = []
    cache_pedidos: dict = {}
    cache_pedidos_totais: dict = {}
    for row in rows:
        numero = _txt(row.get("FATURA"))
        if not numero:
            continue
        data_emissao = _data(row.get("DT_EMISSAO"))
        codigo = _txt(row.get("CODCLI"))
        fantasia = _txt(row.get("FANTASIA")) or _txt(row.get("CLI_NOME"))
        pedido = _txt(row.get("PEDIDO"))
        origem = vendedor_faturamento(row)
        pedido_vendor_id, pedido_vendor_nome = _lookup_vendor_pedido(conn, pedido, cache_pedidos)
        rep = _txt(row.get("REP_NOME")) or _txt(row.get("REPRESENTATE")) or _txt(row.get("REPRESENTANTE")) or _txt(row.get("CODREP"))
        produto = _txt(row.get("DESCRICAO"))
        produto_codigo = _txt(row.get("CODIGO"))
        qtde = _num(row.get("QTDE"))
        preco = _num(row.get("PRECO"))
        valor = _num(row.get("VALOR_LIQ"))
        medida = _txt(row.get("MEDIDA"))
        grupo = _txt(row.get("GRUPO"))
        nat_tipo = _txt(row.get("NAT_TIPO"))
        valor_frete = _num(row.get("VALOR_FRETE"))

        if ("CLICHE" in grupo.upper() or "CLICHÊ" in grupo.upper() or
            "CLICHE" in produto.upper() or "CLICHÊ" in produto.upper()):
            if not grupo or "CLICHE" not in grupo.upper():
                grupo = "CLICHES"
            tipo_item_ref = "CLICHE"
            comissionavel = 0
        else:
            tipo_item_ref = nat_tipo or None
            comissionavel = 1

        # Para DEMO (que vem do financeiro RECEBER_001 com QTDE nominal = 1),
        # buscamos a quantidade fisica real das sacolas no pedido associado em orders.
        # Se o pedido tiver multiplas parcelas DEMO, distribui proporcionalmente ao valor da parcela.
        if (nat_tipo == "DEMO" or numero.startswith("DEMO-") or grupo == "DEMO") and pedido:
            tot_q, tot_v = _lookup_totais_pedido(conn, pedido, cache_pedidos_totais)
            if tot_q > 0:
                if tot_v > 0 and valor > 0:
                    qtde = round(valor * (tot_q / tot_v), 2)
                else:
                    qtde = round(tot_q, 2)
                if qtde > 0:
                    preco = round(valor / qtde, 4)

        rede_nome = _txt(row.get("REDE_NOME"))
        rede_key = _rede_key(_txt(row.get("REDE_CODIGO")))
        cliente_id = m.upsert_customer(conn, fantasia, fantasia, codigo_hint=codigo, cache=cache)
        if "SITE" in rep.upper() or rep.strip() == "00022" or (pedido_vendor_nome and "SITE" in pedido_vendor_nome.upper()):
            vendor_nome = "SITE"
            vendor_id = m.upsert_vendor(conn, "SITE", cache=cache)
        elif eh_responsavel_anfarma(origem) or eh_responsavel_anfarma(pedido_vendor_nome or origem):
            vendor_id = m.upsert_vendor(conn, LABEL_JOSEANE, cache=cache)
            if eh_responsavel_anfarma(origem):
                vendor_nome = origem
            else:
                vendor_nome = pedido_vendor_nome or origem
        else:
            vendor_nome = pedido_vendor_nome or origem
            vendor_id = pedido_vendor_id or m.upsert_vendor(conn, vendor_nome, cache=cache)
        dedupe = m.build_dedupe_key(
            tipo="FATURAMENTO",
            medida_ref="",
            data_ref=data_emissao or "",
            valor_ref=valor,
            documento_ref=numero or pedido,
            cliente_ref=pedido,
            responsavel_ref=produto_codigo or produto,
            extra_refs=[f"PROD:{produto}", f"QTD:{qtde}", f"ORD:{row.get('ORDEM')}"],
        )
        inserts.append((
            None, numero, data_emissao, cliente_id, vendor_id, valor, qtde,
            pedido or None, produto or None, medida or None, agora,
            medida or None, fantasia or None, vendor_nome or None, dedupe,
            0, rede_nome or None, rede_key or None, grupo or None, tipo_item_ref, _txt(row.get("DESC_MARCA")) or None,
            preco, valor, produto_codigo or None, valor_frete, comissionavel,
        ))
    if inserts:
        try:
            cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(invoices)").fetchall()}
            if "valor_frete" not in cols:
                conn.execute("ALTER TABLE invoices ADD COLUMN valor_frete REAL DEFAULT 0")
            if "comissionavel" not in cols:
                conn.execute("ALTER TABLE invoices ADD COLUMN comissionavel INTEGER NOT NULL DEFAULT 1")
        except Exception:
            pass
        conn.executemany(
            """
            INSERT INTO invoices(
                import_id, numero, data_emissao, cliente_id, vendor_id,
                valor, quantidade, pedido, produto, formato,
                created_at, medida_ref, cliente_nome_ref, vendor_nome_ref, dedupe_key,
                is_jit, rede_nome, rede_key, grupo_ref, tipo_item_ref, papel_ref,
                preco_ref, valor_item_ref, produto_codigo_ref, valor_frete, comissionavel
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            inserts,
        )
    return len(inserts)


def _rotulo_status_os(codigo, descricao) -> str | None:
    """Junta codigo e descricao do STATUS_OS: '19 - PEDIDO APROVADO'."""
    rotulo = rotulo_status_os(codigo, descricao)
    return rotulo or None


def _gravar_orcamentos(conn, m, rows: list[dict], agora: str) -> int:
    inserts = []
    vistos = set()
    for row in rows:
        numero = _txt(row.get("NUMERO"))
        if not numero or numero in vistos:
            continue
        vistos.add(numero)
        data_inicio = _data(row.get("DT_INICIO"))
        valor_total = _num(row.get("VALOR_TOTAL"))
        cliente = _txt(row.get("FANTASIA")) or _txt(row.get("CLI_NOME"))
        vendedor = _txt(row.get("VEN_NOME"))
        dedupe = m.build_dedupe_key(
            tipo="ORCAMENTO",
            medida_ref=_txt(row.get("MEDIDA")),
            data_ref=data_inicio or "",
            valor_ref=valor_total,
            documento_ref=numero,
            cliente_ref=cliente,
            responsavel_ref=vendedor,
        )
        inserts.append((
            agora, numero, cliente or None, _txt(row.get("PEDIDO")) or None,
            _txt(row.get("COD_VEN")) or None, vendedor or None, data_inicio,
            _data(row.get("DT_VALIDADE")), _txt(row.get("STATUS")) or None,
            _rotulo_status_os(row.get("STATUS_OS"), row.get("DESC_STATUS")),
            _txt(row.get("TIPO_CONTATO")) or None,
            valor_total, _txt(row.get("UF")) or None,
            (_txt(row.get("DESC_MOTIVO")) or _txt(row.get("MOTIVO"))) or None,
            _txt(row.get("MEDIDA")) or None, cliente or None, vendedor or None, dedupe,
            _num(row.get("QTDE")), _num(row.get("VALOR_BASE")),
            _txt(row.get("OBSERVACAO")) or None, _txt(row.get("OBS")) or None,
            _data(row.get("DT_PREV")), _data(row.get("DT_RETORNO")),
            _txt(row.get("STATUS_OS")) or None, _txt(row.get("PROSPECCAO")) or None,
            _txt(row.get("DESC_PROSPECCAO")) or None, _txt(row.get("FUNCIONARIO")) or None,
            _txt(row.get("NOME_FUNCIONARIO")) or None, _txt(row.get("CODCLI")) or None,
            _txt(row.get("CIDADE")) or None,
        ))
    if inserts:
        conn.executemany(
            """
            INSERT INTO orcamentos(
                created_at, numero, cliente_nome, pedido_id, vendedor_id, vendedor_nome,
                data_inicio, data_validade, status, desc_status, tipo_contato,
                valor_total, uf, motivo, medida_ref, cliente_nome_ref, vendor_nome_ref, dedupe_key,
                quantidade, valor_base, observacao, obs, data_prev, data_retorno,
                status_os, prospeccao, desc_prospeccao, funcionario, nome_funcionario,
                cliente_codigo, cidade
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            inserts,
        )
    return len(inserts)


def _gravar_liquidez(conn, m, rows: list[dict], agora: str, cache: dict) -> int:
    inserts = []
    for row in rows:
        titulo = _txt(row.get("TITULO"))
        if not titulo:
            continue
        codigo = _txt(row.get("CODCLI"))
        fantasia = _txt(row.get("FANTASIA")) or _txt(row.get("CLI_NOME"))
        vendor_nome = _txt(row.get("REP_NOME"))
        pedido = _txt(row.get("PEDIDO"))
        data_pagto = _data(row.get("DT_PAGTO")) or _data(row.get("DT_STATUS")) or _data(row.get("DT_VENCTO"))
        valor_pago = _num(row.get("VALOR_PAGO"))
        valor_liq = _num(row.get("VALOR_LIQ"))
        customer_id = m.upsert_customer(conn, fantasia, fantasia, codigo_hint=codigo, cache=cache)
        vendor_id = m.upsert_vendor(conn, vendor_nome, cache=cache)
        dedupe = m.build_dedupe_key(
            tipo="LIQUIDEZ",
            medida_ref="",
            data_ref=data_pagto or "",
            valor_ref=valor_pago or valor_liq,
            documento_ref=titulo,
            cliente_ref=codigo or fantasia,
            responsavel_ref=vendor_nome,
            extra_refs=[f"PED:{pedido}", f"PARC:{row.get('PARCELA')}"],
        )
        inserts.append((
            None, vendor_id, customer_id, pedido or None, titulo, codigo or None,
            fantasia or None, valor_pago, valor_liq, data_pagto, vendor_nome or None,
            agora, None, dedupe,
        ))
    if inserts:
        conn.executemany(
            """
            INSERT INTO liquidez(
                import_id, vendor_id, customer_id, pedido, titulo, cliente_codigo,
                cliente_nome, valor_pago, valor_liq, data_pagto, responsavel,
                created_at, medida_ref, dedupe_key
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            inserts,
        )
    return len(inserts)


_CDC_LOTE_IN = 200
_RE_SUFIXO_ITEM = re.compile(r"^(.+)[-/](\d{1,4})$")


def _chaves_norm(valores) -> list[str]:
    vistos: set[str] = set()
    saida: list[str] = []
    for bruto in valores or []:
        chave = _txt(bruto)
        if not chave or chave in vistos:
            continue
        vistos.add(chave)
        saida.append(chave)
    return saida


def _chaves_com_documento_pai(valores) -> list[str]:
    """Item do log (FATURA-seq / NUMERO/seq) tambem busca o documento pai."""
    saida = _chaves_norm(valores)
    vistos = set(saida)
    for chave in list(saida):
        match = _RE_SUFIXO_ITEM.match(chave)
        if not match:
            continue
        pai = (match.group(1) or "").strip()
        if pai and pai not in vistos:
            vistos.add(pai)
            saida.append(pai)
    return saida


def _delete_in(conn, tabela: str, coluna: str, chaves: list[str]) -> int:
    total = 0
    for i in range(0, len(chaves), _CDC_LOTE_IN):
        lote = chaves[i : i + _CDC_LOTE_IN]
        marcas = ",".join("?" for _ in lote)
        cur = conn.execute(
            f"DELETE FROM {tabela} WHERE TRIM(COALESCE({coluna}, '')) IN ({marcas})",
            lote,
        )
        total += int(cur.rowcount or 0)
    return total


def _delete_in_pedidos_sisplan(conn, chaves: list[str]) -> int:
    total = 0
    for i in range(0, len(chaves), _CDC_LOTE_IN):
        lote = chaves[i : i + _CDC_LOTE_IN]
        marcas = ",".join("?" for _ in lote)
        cur = conn.execute(
            f"DELETE FROM orders WHERE TRIM(COALESCE(pedido, '')) IN ({marcas}) AND UPPER(TRIM(COALESCE(origem_ref, ''))) <> 'HISTORICO'",
            lote,
        )
        total += int(cur.rowcount or 0)
    return total


def _select_in(sql: str, coluna: str, chaves: list[str], fb_conn: Any = None) -> list[dict]:
    linhas: list[dict] = []
    for i in range(0, len(chaves), _CDC_LOTE_IN):
        lote = chaves[i : i + _CDC_LOTE_IN]
        consulta = anexar_and(sql, in_trim(coluna, len(lote)))
        linhas.extend(executar_select_dicts(consulta, lote, conn=fb_conn))
    return linhas


def recarregar_pedidos(conn: sqlite3.Connection, numeros, fb_conn: Any = None) -> int:
    """Apaga e regrava so os pedidos cujos numeros mudaram no Sisplan."""
    from crm_npd import legacy_monolith as m
    from crm_npd.config import HISTORICO_CORTE

    chaves = _chaves_com_documento_pai(numeros)
    if not chaves:
        return 0
    rows = _select_in(CRM_PEDIDOS, "P.NUMERO", chaves, fb_conn=fb_conn)
    corte = (HISTORICO_CORTE or "").strip()
    if corte:
        rows = [r for r in rows if (_data(r.get("DT_EMISSAO")) or "") >= corte]
    _delete_in_pedidos_sisplan(conn, chaves)
    if not rows:
        return 0
    agora = m.now_iso()
    cache = m.build_import_entity_cache(conn)
    gravadas = _gravar_pedidos(conn, m, rows, agora, cache, origem_ref="SISPLAN")
    aplicar_carteira_anfarma(conn)
    logger.info("cdc.pedidos chaves=%s linhas=%s", len(chaves), gravadas)
    return gravadas


def recarregar_faturamento(conn: sqlite3.Connection, *, faturas=None, pedidos=None, fb_conn: Any = None) -> int:
    """Apaga e regrava NFs (e DEMO/entrada) das chaves que o CDC viu."""
    from crm_npd import legacy_monolith as m

    fats = _chaves_com_documento_pai(faturas)
    peds = _chaves_com_documento_pai(pedidos)
    if not fats and not peds:
        return 0
    rows: list[dict] = []
    if fats:
        rows.extend(_select_in(CRM_FATURAMENTO, "N.FATURA", fats, fb_conn=fb_conn))
        rows.extend(_select_in(CRM_FATURAMENTO_ENTRADA, "NE.NOTAFISCAL", fats, fb_conn=fb_conn))
        rows.extend(_select_in(CRM_FATURAMENTO_ENTRADA, "NEI.NUMERO", fats, fb_conn=fb_conn))
        rows.extend(_select_in(CRM_FATURAMENTO_DEMO, "R.NUMERO", fats, fb_conn=fb_conn))
    if peds:
        rows.extend(_select_in(CRM_FATURAMENTO, "NI.PEDIDO", peds, fb_conn=fb_conn))
        rows.extend(_select_in(CRM_FATURAMENTO_ENTRADA, "NEI.PEDIDO", peds, fb_conn=fb_conn))
        rows.extend(_select_in(CRM_FATURAMENTO_DEMO, "R.PEDIDO", peds, fb_conn=fb_conn))
    vistos: set[tuple] = set()
    unicas: list[dict] = []
    for row in rows:
        chave = (
            _txt(row.get("FATURA")),
            _txt(row.get("CODIGO")),
            _txt(row.get("ORDEM")),
            _txt(row.get("PEDIDO")),
            _txt(row.get("VALOR_LIQ")),
        )
        if chave in vistos:
            continue
        vistos.add(chave)
        unicas.append(row)
    numeros_local = {_txt(r.get("FATURA")) for r in unicas}
    numeros_local.update(fats)
    numeros_local.update(f"E-{f}" for f in fats)
    numeros_local.update(f"DEMO-{f}" for f in fats)
    numeros_local = [n for n in numeros_local if n]
    if numeros_local:
        _delete_in(conn, "invoices", "numero", numeros_local)
    for fat in fats:
        conn.execute("DELETE FROM invoices WHERE numero LIKE ?", (f"DEMO-{fat}-%",))
    if peds:
        _delete_in(conn, "invoices", "pedido", peds)
    agora = m.now_iso()
    cache = m.build_import_entity_cache(conn)
    gravadas = _gravar_faturamento(conn, m, unicas, agora, cache)
    aplicar_carteira_anfarma(conn)
    logger.info("cdc.faturamento fats=%s peds=%s linhas=%s", len(fats), len(peds), gravadas)
    return gravadas


def recarregar_orcamentos(conn: sqlite3.Connection, numeros, fb_conn: Any = None) -> int:
    """Apaga e regrava so os orcamentos (OS) cujos numeros mudaram."""
    from crm_npd import legacy_monolith as m

    chaves = _chaves_norm(numeros)
    if not chaves:
        return 0
    rows = _select_in(CRM_ORCAMENTOS, "O.NUMERO", chaves, fb_conn=fb_conn)
    _delete_in(conn, "orcamentos", "numero", chaves)
    agora = m.now_iso()
    gravadas = _gravar_orcamentos(conn, m, rows, agora)
    logger.info("cdc.orcamentos chaves=%s linhas=%s", len(chaves), gravadas)
    return gravadas


def _formatar_cep(raw: str) -> str:
    dig = re.sub(r"\D+", "", raw or "")
    if len(dig) == 8:
        return f"{dig[:5]}-{dig[5:]}"
    return (raw or "").strip()


def _formatar_endereco_entidade(row: dict) -> str:
    logradouro = _txt(row.get("ENDERECO"))
    numero = _txt(row.get("NUMERO"))
    complemento = _txt(row.get("COMPLEMENTO"))
    bairro = _txt(row.get("BAIRRO"))
    cidade = _txt(row.get("CIDADE"))
    uf = _txt(row.get("UF")).upper()
    cep = _formatar_cep(_txt(row.get("CEP")))

    partes: list[str] = []
    if logradouro:
        partes.append(f"{logradouro}, {numero}" if numero else logradouro)
    if complemento:
        partes.append(complemento)
    if bairro:
        partes.append(bairro)
    if cidade and uf:
        partes.append(f"{cidade}/{uf}")
    elif cidade:
        partes.append(cidade)
    elif uf:
        partes.append(uf)
    if cep:
        partes.append(f"CEP {cep}")
    return " · ".join(partes)


def _formatar_telefone_entidade(row: dict) -> str:
    ddd = re.sub(r"\D+", "", _txt(row.get("DDD_FONE")))
    fone = _txt(row.get("TELEFONE")) or _txt(row.get("FONE_COMPL")) or _txt(row.get("FONE_COB"))
    if not fone:
        return ""
    if ddd and not fone.startswith("(") and not fone.startswith(ddd):
        return f"({ddd}) {fone}"
    return fone


def _prioridade_contato(tipo: str) -> int:
    t = (tipo or "").strip().upper()
    if "COMPR" in t:
        return 0
    if "COMERC" in t or "VEND" in t or "GEREN" in t:
        return 1
    if "AGEND" in t or "FINANC" in t:
        return 2
    if "NFE" in t:
        return 3
    return 4


def _montar_mapa_contatos(contatos_rows: list[dict]) -> tuple[dict[str, str], dict[str, str]]:
    """Escolhe o melhor contato (nome + fone) por CODCLI."""
    melhor: dict[str, tuple[int, str]] = {}
    for row in contatos_rows:
        cod = _txt(row.get("CODCLI"))
        nome = _txt(row.get("NOME"))
        if not cod or not nome:
            continue
        fone = _txt(row.get("FONE"))
        tipo = _txt(row.get("TIPO"))
        prio = _prioridade_contato(tipo)
        # Ignora fone lixo muito curto (ex: '33')
        fone_ok = fone if len(re.sub(r"\D+", "", fone)) >= 8 else ""
        texto = f"{nome} ({fone_ok})" if fone_ok else nome
        if cod not in melhor or prio < melhor[cod][0]:
            melhor[cod] = (prio, texto)

    exato = {cod: txt for cod, (_, txt) in melhor.items()}
    norm: dict[str, str] = {}
    for cod, txt in exato.items():
        cn = cod.lstrip("0")
        if cn and cn not in norm:
            norm[cn] = txt
    return exato, norm


def sincronizar_status_entidades(
    conn: sqlite3.Connection,
    *,
    fb_conn: Any = None,
    rows: list[dict] | None = None,
    contatos_rows: list[dict] | None = None,
) -> int:
    """Atualiza status (bloqueado/ativo) e dados cadastrais em customers a partir de ENTIDADE_001."""
    from crm_npd import legacy_monolith as m

    cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(customers)").fetchall()}
    for col_def in (
        ("bloqueado", "INTEGER NOT NULL DEFAULT 0"),
        ("ativo_sisplan", "INTEGER NOT NULL DEFAULT 1"),
        ("cnpj", "TEXT"),
        ("ie", "TEXT"),
        ("razao_social", "TEXT"),
        ("endereco", "TEXT"),
        ("telefone", "TEXT"),
        ("email", "TEXT"),
        ("contato", "TEXT"),
        ("cidade", "TEXT"),
        ("uf", "TEXT"),
    ):
        if col_def[0] not in cols:
            conn.execute(f"ALTER TABLE customers ADD COLUMN {col_def[0]} {col_def[1]}")

    entidades = rows if rows is not None else executar_select_dicts(CRM_ENTIDADES_STATUS, conn=fb_conn)
    if not entidades:
        return 0

    if contatos_rows is None and rows is None:
        try:
            contatos_rows = executar_select_dicts(CRM_ENTIDADES_CONTATOS, conn=fb_conn)
        except Exception:
            contatos_rows = []
    cont_exato, cont_norm = _montar_mapa_contatos(contatos_rows or [])

    dados_exato: dict[str, tuple] = {}
    dados_norm: dict[str, tuple] = {}
    for row in entidades:
        cod = _txt(row.get("CODCLI"))
        if not cod:
            continue
        bloq = 1 if _txt(row.get("BLOQUEIO")).upper() == "S" else 0
        ativ = 0 if _txt(row.get("ATIVO")).upper() == "N" else 1
        cnpj = _txt(row.get("CNPJ"))
        ie = _txt(row.get("IE"))
        razao = _txt(row.get("RAZAO_SOCIAL"))
        endereco = _formatar_endereco_entidade(row)
        telefone = _formatar_telefone_entidade(row)
        email = _txt(row.get("EMAIL"))
        cidade = _txt(row.get("CIDADE"))
        uf = _txt(row.get("UF")).upper()
        contato = cont_exato.get(cod) or cont_norm.get(cod.lstrip("0")) or ""
        tupla = (bloq, ativ, cnpj, ie, razao, endereco, telefone, email, contato, cidade, uf)
        dados_exato[cod] = tupla
        cod_n = cod.lstrip("0")
        if cod_n and cod_n not in dados_norm:
            dados_norm[cod_n] = tupla

    clientes = conn.execute(
        """
        SELECT id, COALESCE(codigo, '') AS codigo,
               COALESCE(bloqueado, 0) AS bloqueado,
               COALESCE(ativo_sisplan, 1) AS ativo_sisplan,
               COALESCE(cnpj, '') AS cnpj,
               COALESCE(ie, '') AS ie,
               COALESCE(razao_social, '') AS razao_social,
               COALESCE(endereco, '') AS endereco,
               COALESCE(telefone, '') AS telefone,
               COALESCE(email, '') AS email,
               COALESCE(contato, '') AS contato,
               COALESCE(cidade, '') AS cidade,
               COALESCE(uf, '') AS uf
        FROM customers
        """
    ).fetchall()

    updates: list[tuple] = []
    for cli in clientes:
        cod = str(cli["codigo"] or "").strip()
        if not cod:
            continue
        tupla = dados_exato.get(cod) or dados_norm.get(cod.lstrip("0"))
        if tupla is None:
            continue
        bloq, ativ, cnpj, ie, razao, endereco, telefone, email, contato, cidade, uf = tupla
        novo_cidade = cidade or str(cli["cidade"] or "")
        novo_uf = uf or str(cli["uf"] or "")
        novo_cnpj = cnpj or str(cli["cnpj"] or "")
        novo_ie = ie or str(cli["ie"] or "")
        novo_razao = razao or str(cli["razao_social"] or "")
        novo_end = endereco or str(cli["endereco"] or "")
        novo_tel = telefone or str(cli["telefone"] or "")
        novo_email = email or str(cli["email"] or "")
        novo_cont = contato or str(cli["contato"] or "")
        atual_tupla = (
            int(cli["bloqueado"] or 0),
            int(cli["ativo_sisplan"] if cli["ativo_sisplan"] is not None else 1),
            str(cli["cnpj"] or ""),
            str(cli["ie"] or ""),
            str(cli["razao_social"] or ""),
            str(cli["endereco"] or ""),
            str(cli["telefone"] or ""),
            str(cli["email"] or ""),
            str(cli["contato"] or ""),
            str(cli["cidade"] or ""),
            str(cli["uf"] or ""),
        )
        nova_tupla = (bloq, ativ, novo_cnpj, novo_ie, novo_razao, novo_end, novo_tel, novo_email, novo_cont, novo_cidade, novo_uf)
        if atual_tupla != nova_tupla:
            updates.append((*nova_tupla, int(cli["id"])))

    if updates:
        conn.executemany(
            """
            UPDATE customers
            SET bloqueado = ?, ativo_sisplan = ?, cnpj = ?, ie = ?, razao_social = ?,
                endereco = ?, telefone = ?, email = ?, contato = ?, cidade = ?, uf = ?
            WHERE id = ?
            """,
            updates,
        )

    m.set_setting(conn, "sisplan_entidades_status_synced_at", m.now_iso())
    logger.info("sync.entidades_status lidas=%s atualizadas=%s", len(entidades), len(updates))
    return len(updates)


def sincronizar_pagamentos_pedidos(
    conn: sqlite3.Connection,
    *,
    fb_conn: Any = None,
    rows: list[dict] | None = None,
) -> int:
    """Atualiza forma_pagamento, condicao_pagamento e comprador_ref em orders a partir de PEDIDO_001."""
    cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(orders)").fetchall()}
    for col in ("forma_pagamento", "condicao_pagamento", "comprador_ref"):
        if col not in cols:
            conn.execute(f"ALTER TABLE orders ADD COLUMN {col} TEXT")

    pag_rows = rows if rows is not None else executar_select_dicts(CRM_PEDIDOS_PAGAMENTO, conn=fb_conn)
    if not pag_rows:
        return 0

    por_ped: dict[str, tuple[str, str, str]] = {}
    for row in pag_rows:
        ped = _txt(row.get("PEDIDO"))
        if not ped:
            continue
        fp = _txt(row.get("FORMA_PAGAMENTO"))
        cp = _txt(row.get("CONDICAO_PAGAMENTO"))
        comp = _txt(row.get("COMPRADOR"))
        if fp or cp or comp:
            por_ped[ped] = (fp, cp, comp)

    existentes = conn.execute(
        """
        SELECT DISTINCT pedido,
               COALESCE(forma_pagamento, '') AS fp,
               COALESCE(condicao_pagamento, '') AS cp,
               COALESCE(comprador_ref, '') AS comp
        FROM orders
        WHERE pedido IS NOT NULL AND TRIM(pedido) <> ''
        """
    ).fetchall()

    updates: list[tuple[str, str, str, str]] = []
    vistos: set[str] = set()
    for ex in existentes:
        ped_raw = str(ex["pedido"] or "")
        ped = ped_raw.strip()
        if not ped or ped_raw in vistos:
            continue
        vistos.add(ped_raw)
        novo = por_ped.get(ped) or por_ped.get(ped.lstrip("0"))
        if novo is None:
            continue
        if (str(ex["fp"] or ""), str(ex["cp"] or ""), str(ex["comp"] or "")) != novo:
            updates.append((novo[0], novo[1], novo[2], ped_raw))

    if updates:
        conn.executemany(
            """
            UPDATE orders
            SET forma_pagamento = ?, condicao_pagamento = ?, comprador_ref = ?
            WHERE pedido = ?
            """,
            updates,
        )

    logger.info("sync.pagamentos_pedidos lidos=%s atualizados=%s", len(pag_rows), len(updates))
    return len(updates)
