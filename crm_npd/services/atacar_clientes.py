"""Servico da tela 'Atacar Clientes' (rotina semanal de recompra).

Agrupa compras por identidade comercial e por data distinta de emissao
(pedidos programados tirados no mesmo dia contam como uma unica compra),
calcula o intervalo entre a ultima e a penultima compra e separa os
clientes em duas faixas:
- 6 meses sem comprar (180 a 364 dias)
- 12 meses ou mais sem comprar (365+ dias)
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date, datetime
from typing import Any, Optional


MIN_DIAS_6M = 180
MIN_DIAS_12M = 365
DIAS_PROXIMO_RECOMPRA = 30


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
        (table,),
    ).fetchone()
    return row is not None


def _table_cols(conn: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    except Exception:
        return set()


def _parse_iso_date(raw: Any) -> Optional[date]:
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").date()
    except Exception:
        return None


def _col_or_null(cols: set[str], alias: str, col: str, default: str = "NULL") -> str:
    return f"{alias}.{col}" if col in cols else default


def _build_last_vendor_map_local(conn: sqlite3.Connection) -> dict[str, int]:
    """Determina o vendedor da movimentacao mais recente por identidade."""
    has_cir = _table_exists(conn, "customer_identity_rules")
    has_inv = _table_exists(conn, "invoices")
    has_ord = _table_exists(conn, "orders")

    cir_join_i = "LEFT JOIN customer_identity_rules cir ON cir.customer_id = i.cliente_id" if has_cir else ""
    cir_join_o = "LEFT JOIN customer_identity_rules cir ON cir.customer_id = o.cliente_id" if has_cir else ""
    ik_i = "COALESCE(NULLIF(TRIM(cir.identity_key), ''), 'CLIENTE:' || i.cliente_id)" if has_cir else "'CLIENTE:' || i.cliente_id"
    ik_o = "COALESCE(NULLIF(TRIM(cir.identity_key), ''), 'CLIENTE:' || o.cliente_id)" if has_cir else "'CLIENTE:' || o.cliente_id"

    parts: list[str] = []
    if has_inv:
        parts.append(f"""
            SELECT
                {ik_i} AS identity_key,
                i.vendor_id AS vendor_id,
                date(i.data_emissao) AS mov_date,
                1 AS mov_priority,
                COALESCE(i.id, 0) AS mov_id
            FROM invoices i
            {cir_join_i}
            WHERE i.data_emissao IS NOT NULL
              AND COALESCE(i.cliente_id, 0) > 0
              AND COALESCE(i.vendor_id, 0) > 0
        """)
    if has_ord:
        parts.append(f"""
            SELECT
                {ik_o} AS identity_key,
                o.vendor_id AS vendor_id,
                date(o.data_emissao) AS mov_date,
                2 AS mov_priority,
                COALESCE(o.id, 0) AS mov_id
            FROM orders o
            {cir_join_o}
            WHERE o.data_emissao IS NOT NULL
              AND COALESCE(o.cliente_id, 0) > 0
              AND COALESCE(o.vendor_id, 0) > 0
        """)

    if not parts:
        return {}

    sql = f"""
        WITH movs AS (
            {' UNION ALL '.join(parts)}
        )
        SELECT identity_key, vendor_id
        FROM movs
        WHERE COALESCE(identity_key, '') <> ''
        ORDER BY identity_key ASC, mov_date DESC, mov_priority DESC, mov_id DESC
    """
    out: dict[str, int] = {}
    for r in conn.execute(sql).fetchall():
        ident = str(r["identity_key"] or "").strip()
        if ident and ident not in out:
            out[ident] = int(r["vendor_id"] or 0)
    return out


def _build_orders_query(conn: sqlite3.Connection) -> str:
    """Monta a query de pedidos validos de forma tolerante ao schema."""
    o_cols = _table_cols(conn, "orders")
    c_cols = _table_cols(conn, "customers")
    v_cols = _table_cols(conn, "vendors")
    has_cir = _table_exists(conn, "customer_identity_rules")
    cir_cols = _table_cols(conn, "customer_identity_rules") if has_cir else set()

    if has_cir:
        cir_join = "LEFT JOIN customer_identity_rules cir ON cir.customer_id = o.cliente_id"
        ik_expr = "COALESCE(NULLIF(TRIM(cir.identity_key), ''), 'CLIENTE:' || o.cliente_id)"
        ident_nome_expr = "NULLIF(TRIM(cir.identity_nome), '')" if "identity_nome" in cir_cols else "NULL"
        matriz_id_expr = "COALESCE(cir.matriz_customer_id, 0)" if "matriz_customer_id" in cir_cols else "0"
    else:
        cir_join = ""
        ik_expr = "'CLIENTE:' || o.cliente_id"
        ident_nome_expr = "NULL"
        matriz_id_expr = "0"

    c_fantasia = _col_or_null(c_cols, "c", "fantasia", "''")
    c_nome = _col_or_null(c_cols, "c", "nome", "''")
    c_codigo = _col_or_null(c_cols, "c", "codigo", "''")
    c_cidade = _col_or_null(c_cols, "c", "cidade", "''")
    c_uf = _col_or_null(c_cols, "c", "uf", "''")
    c_bloqueado = _col_or_null(c_cols, "c", "bloqueado", "0")
    c_ativo = _col_or_null(c_cols, "c", "ativo_sisplan", "1")

    o_cli_nome = _col_or_null(o_cols, "o", "cliente_nome_ref", "''")
    o_cidade = _col_or_null(o_cols, "o", "cidade", "''")
    o_uf = _col_or_null(o_cols, "o", "uf", "''")
    o_prod_ref = _col_or_null(o_cols, "o", "produto_ref", "''")
    o_prod_cod = _col_or_null(o_cols, "o", "produto_codigo_ref", "''")
    o_medida = _col_or_null(o_cols, "o", "medida_ref", "''")
    o_grupo = _col_or_null(o_cols, "o", "grupo_ref", "''")
    o_papel = _col_or_null(o_cols, "o", "papel_ref", "''")
    o_tipo_item = _col_or_null(o_cols, "o", "tipo_item_ref", "''")
    o_preco = _col_or_null(o_cols, "o", "preco_ref", "0")
    o_valor_item = _col_or_null(o_cols, "o", "valor_item_ref", "0")
    o_entrega = _col_or_null(o_cols, "o", "entrega_pedido", "''")
    o_condicao = _col_or_null(o_cols, "o", "condicao_entrega", "''")

    v_nome = _col_or_null(v_cols, "v", "nome", "''")
    v_tipo = _col_or_null(v_cols, "v", "tipo", "''")

    filtros_extra: list[str] = []
    if "situacao_pedido" in o_cols and "pedido_cancelado" in o_cols:
        filtros_extra.append(
            "AND UPPER(TRIM(COALESCE(o.situacao_pedido, ''))) <> 'CANCELADO' "
            "AND (TRIM(COALESCE(o.situacao_pedido, '')) <> '' OR COALESCE(o.pedido_cancelado, 0) = 0)"
        )
    elif "situacao_pedido" in o_cols:
        filtros_extra.append("AND UPPER(TRIM(COALESCE(o.situacao_pedido, ''))) <> 'CANCELADO'")
    elif "pedido_cancelado" in o_cols:
        filtros_extra.append("AND COALESCE(o.pedido_cancelado, 0) = 0")
    if "grupo_ref" in o_cols:
        filtros_extra.append("AND UPPER(COALESCE(o.grupo_ref, '')) NOT LIKE '%CLICHE%'")
    if "tipo_item_ref" in o_cols:
        filtros_extra.append("AND UPPER(COALESCE(o.tipo_item_ref, '')) <> 'CLICHE'")
    if "condicao_entrega" in o_cols:
        if "origem_ref" in o_cols:
            filtros_extra.append(
                "AND (UPPER(TRIM(COALESCE(o.origem_ref, ''))) = 'HISTORICO' "
                "OR UPPER(REPLACE(TRIM(COALESCE(o.condicao_entrega, '')), ' ', '')) NOT LIKE '%98%JIT%')"
            )
        else:
            filtros_extra.append(
                "AND UPPER(REPLACE(TRIM(COALESCE(o.condicao_entrega, '')), ' ', '')) NOT LIKE '%98%JIT%'"
            )

    return f"""
        SELECT
            o.id,
            o.cliente_id,
            o.vendor_id,
            TRIM(COALESCE(o.pedido, '')) AS pedido,
            date(o.data_emissao) AS data_emissao,
            COALESCE(o.quantidade, 0) AS quantidade,
            COALESCE({o_preco}, 0) AS preco_ref,
            COALESCE(NULLIF({o_valor_item}, 0), o.valor, 0) AS valor_total,
            COALESCE({o_prod_ref}, '') AS produto_ref,
            COALESCE({o_prod_cod}, '') AS produto_codigo_ref,
            COALESCE({o_medida}, '') AS medida_ref,
            COALESCE({o_grupo}, '') AS grupo_ref,
            COALESCE({o_papel}, '') AS papel_ref,
            COALESCE({o_tipo_item}, '') AS tipo_item_ref,
            COALESCE({o_entrega}, '') AS entrega_pedido,
            COALESCE({o_condicao}, '') AS condicao_entrega,
            {ik_expr} AS identity_key,
            COALESCE({ident_nome_expr}, NULLIF(TRIM({c_fantasia}), ''), NULLIF(TRIM({c_nome}), ''), NULLIF(TRIM({o_cli_nome}), ''), 'Cliente') AS identity_nome,
            {matriz_id_expr} AS matriz_customer_id,
            COALESCE({c_codigo}, '') AS cliente_codigo,
            COALESCE(NULLIF(TRIM({c_cidade}), ''), NULLIF(TRIM({o_cidade}), ''), '') AS cidade,
            COALESCE(NULLIF(TRIM({c_uf}), ''), NULLIF(TRIM({o_uf}), ''), '') AS uf,
            COALESCE({c_bloqueado}, 0) AS cliente_bloqueado,
            COALESCE({c_ativo}, 1) AS cliente_ativo,
            COALESCE({v_nome}, '') AS vendor_nome,
            COALESCE({v_tipo}, '') AS vendor_tipo
        FROM orders o
        LEFT JOIN customers c ON c.id = o.cliente_id
        LEFT JOIN vendors v ON v.id = o.vendor_id
        {cir_join}
        WHERE o.data_emissao IS NOT NULL
          AND date(o.data_emissao) <= date(?)
          AND COALESCE(o.cliente_id, 0) > 0
          AND TRIM(COALESCE(o.pedido, '')) <> ''
          {' '.join(filtros_extra)}
    """


def _consolidar_itens_dia(linhas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Consolida itens comprados na mesma data (inclusive de pedidos programados)."""
    grupos: dict[tuple[str, str, str, float], dict[str, Any]] = {}

    for row in linhas:
        prod = str(row.get("produto_ref") or "").strip()
        medida = str(row.get("medida_ref") or "").strip()
        grupo = str(row.get("grupo_ref") or "").strip()
        papel = str(row.get("papel_ref") or "").strip()
        qtd = float(row.get("quantidade") or 0.0)
        val = float(row.get("valor_total") or 0.0)
        preco = float(row.get("preco_ref") or 0.0)
        if preco <= 0 and qtd > 0 and val > 0:
            preco = val / qtd

        if not prod:
            partes = [p for p in (grupo, medida, papel) if p]
            prod = " · ".join(partes) if partes else "Item sem descrição"

        chave = (prod.upper(), medida.upper(), papel.upper(), round(preco, 4))
        pedido_num = str(row.get("pedido") or "").strip()

        if chave not in grupos:
            grupos[chave] = {
                "produto": prod,
                "medida": medida,
                "papel": papel,
                "grupo": grupo,
                "quantidade": 0.0,
                "valor_unitario": preco,
                "valor_total": 0.0,
                "pedidos_set": set(),
            }

        item = grupos[chave]
        item["quantidade"] += qtd
        item["valor_total"] += val
        if pedido_num:
            item["pedidos_set"].add(pedido_num)

    resultado: list[dict[str, Any]] = []
    for item in grupos.values():
        qtd_total = float(item["quantidade"])
        val_total = float(item["valor_total"])
        unit = float(item["valor_unitario"])
        if unit <= 0 and qtd_total > 0 and val_total > 0:
            unit = val_total / qtd_total
        resultado.append({
            "produto": item["produto"],
            "medida": item["medida"],
            "papel": item["papel"],
            "grupo": item["grupo"],
            "quantidade": qtd_total,
            "valor_unitario": unit,
            "valor_total": val_total,
            "qtd_pedidos_item": len(item["pedidos_set"]),
        })

    resultado.sort(key=lambda x: (-x["valor_total"], -x["quantidade"], x["produto"]))
    return resultado


def _chave_ordenacao(cliente: dict[str, Any]) -> tuple:
    """Ordena priorizando quem ja atingiu/passou do intervalo de recompra.

    1. Ja atingiu ou passou do intervalo (saldo >= 0): maior excedente primeiro.
    2. Ainda dentro do intervalo (saldo < 0): quem esta mais perto de atingir primeiro.
    3. Apenas 1 compra (sem intervalo): mais dias sem comprar primeiro.
    """
    if cliente["intervalo_dias"] is not None:
        saldo = int(cliente["saldo_recompra"])
        grupo = 0 if saldo >= 0 else 1
        return (grupo, -saldo, -float(cliente["valor_ultima_compra"]), -int(cliente["dias_sem_comprar"]))
    return (2, -int(cliente["dias_sem_comprar"]), -float(cliente["valor_ultima_compra"]), cliente["cliente_nome"])


def _norm_equipe(vendor_nome: str, vendor_tipo: str) -> str:
    vn = (vendor_nome or "").strip().upper()
    vt = (vendor_tipo or "").strip().upper()
    if vn == "SITE" or vt == "SITE":
        return "SITE"
    if vt == "INTERNO":
        return "INTERNO"
    return "EXTERNO"


def _norm_formato(val: str) -> str:
    return "".join((val or "").strip().upper().split())


def _parece_logradouro_local(valor: str) -> bool:
    import re
    s = (valor or "").strip()
    if not s:
        return True
    if re.search(
        r"^(R |R\. ?|RUA |AV |AV\. ?|AVENIDA |ROD |ROD\. ?|RODOVIA |AL |AL\. ?|"
        r"TRAV |TV |PCA |PRACA |PRAÇA |PC |EST |ESTRADA |SRV |SERVID|CALD |"
        r"1A RUA|BR-)",
        s,
        re.I,
    ):
        return True
    up = s.upper()
    if " - LADO " in up or " LADO IMPAR" in up or " LADO PAR" in up:
        return True
    return False


def _matches_filtros_extras(cliente: dict[str, Any], filtros: dict[str, list[str]]) -> bool:
    if not filtros:
        return True

    equipes = [str(v).strip().upper() for v in (filtros.get("equipe") or []) if str(v).strip()]
    if equipes and cliente.get("vendor_equipe") not in equipes:
        return False

    vendedores = {str(v).strip().upper() for v in (filtros.get("vendedor") or []) if str(v).strip()}
    if vendedores and str(cliente.get("vendor_nome") or "").strip().upper() not in vendedores:
        return False

    ufs = {str(v).strip().upper() for v in (filtros.get("uf") or []) if str(v).strip()}
    if ufs and str(cliente.get("uf") or "").strip().upper() not in ufs:
        return False

    cidades = {str(v).strip().upper() for v in (filtros.get("cidade") or []) if str(v).strip()}
    if cidades and str(cliente.get("cidade") or "").strip().upper() not in cidades:
        return False

    itens = cliente.get("itens") or []

    grupos = {str(v).strip().upper() for v in (filtros.get("grupo") or []) if str(v).strip()}
    if grupos:
        if not any(str(it.get("grupo") or "").strip().upper() in grupos for it in itens):
            return False

    formatos = {_norm_formato(str(v)) for v in (filtros.get("formato") or []) if str(v).strip()}
    if formatos:
        if not any(_norm_formato(str(it.get("medida") or "")) in formatos for it in itens):
            return False

    papeis = {str(v).strip().upper() for v in (filtros.get("papel") or []) if str(v).strip()}
    if papeis:
        if not any(str(it.get("papel") or "").strip().upper() in papeis for it in itens):
            return False

    return True


def _matches_search(cliente: dict[str, Any], q_upper: str) -> bool:
    if not q_upper:
        return True
    campos = [
        cliente.get("cliente_nome", ""),
        cliente.get("cliente_codigo", ""),
        cliente.get("cidade", ""),
        cliente.get("uf", ""),
        cliente.get("vendor_nome", ""),
        " ".join(cliente.get("numeros_pedidos", [])),
    ]
    for c in campos:
        if q_upper in str(c or "").upper():
            return True
    for it in cliente.get("itens", []):
        if (
            q_upper in str(it.get("produto", "")).upper()
            or q_upper in str(it.get("medida", "")).upper()
            or q_upper in str(it.get("papel", "")).upper()
            or q_upper in str(it.get("grupo", "")).upper()
        ):
            return True
    return False


EXCEL_HEADERS_ATACAR = [
    "Cliente",
    "Código",
    "Cidade",
    "UF",
    "Vendedor",
    "Equipe",
    "Status cadastro",
    "Dias sem comprar",
    "Status recompra",
    "Ciclo (dias)",
    "Última compra",
    "Penúltima compra",
    "Qtd compras histórico",
    "Pedido(s)",
    "Programado",
    "Última entrega",
    "Grupo",
    "Produto",
    "Formato / Medida",
    "Tipo de papel",
    "Quantidade",
    "Valor unitário",
    "Valor item",
    "Valor total última compra",
]


def _status_cadastro_label(bloqueado: bool, inativo: bool) -> str:
    if bloqueado and inativo:
        return "Bloqueado / Inativo"
    if bloqueado:
        return "Bloqueado"
    if inativo:
        return "Inativo"
    return "Ativo"


def linhas_excel_atacar_clientes(lista: list[dict[str, Any]]) -> list[list[Any]]:
    """Monta linhas horizontais por item da ultima compra para exportacao Excel."""
    rows: list[list[Any]] = []
    for c in lista:
        ult_str = c["ultima_data"].strftime("%d/%m/%Y") if c.get("ultima_data") else ""
        pen_str = c["penultima_data"].strftime("%d/%m/%Y") if c.get("penultima_data") else ""
        ent_str = (
            c["ultima_entrega_programada"].strftime("%d/%m/%Y")
            if c.get("ultima_entrega_programada")
            else ""
        )
        pedidos_str = ", ".join(c.get("numeros_pedidos") or [])
        prog_str = f"Sim ({c['qtd_pedidos_mesmo_dia']} peds)" if c.get("pedido_programado") else "Não"
        equipe_map = {"INTERNO": "Interna", "EXTERNO": "Externa", "SITE": "Site"}
        equipe_lbl = equipe_map.get(str(c.get("vendor_equipe") or "").upper(), "Externa")
        status_cad = _status_cadastro_label(bool(c.get("bloqueado")), bool(c.get("inativo")))
        itens = c.get("itens") or [
            {"grupo": "", "produto": "", "medida": "", "papel": "", "quantidade": 0.0, "valor_unitario": 0.0, "valor_total": 0.0}
        ]
        for it in itens:
            rows.append([
                c.get("cliente_nome") or "",
                c.get("cliente_codigo") or "",
                c.get("cidade") or "",
                c.get("uf") or "",
                c.get("vendor_nome") or "",
                equipe_lbl,
                status_cad,
                int(c.get("dias_sem_comprar") or 0),
                c.get("recompra_label") or "",
                int(c["intervalo_dias"]) if c.get("intervalo_dias") is not None else "",
                ult_str,
                pen_str,
                int(c.get("total_compras_distintas") or 0),
                pedidos_str,
                prog_str,
                ent_str,
                it.get("grupo") or "",
                it.get("produto") or "",
                it.get("medida") or "",
                it.get("papel") or "",
                float(it.get("quantidade") or 0.0),
                float(it.get("valor_unitario") or 0.0),
                float(it.get("valor_total") or 0.0),
                float(c.get("valor_ultima_compra") or 0.0),
            ])
    return rows


def listar_clientes_para_atacar(
    conn: sqlite3.Connection,
    *,
    vendor_id: Optional[int] = None,
    hoje: Optional[date] = None,
    q: str = "",
    status_filtro: str = "",
    filtros: Optional[dict[str, list[str]]] = None,
    mostrar_bloqueados: bool = False,
    mostrar_inativos: bool = True,
    exclude_site_when_all: bool = True,
    last_vendor_map: Optional[dict[str, int]] = None,
) -> dict[str, Any]:
    """Retorna as duas tabelas (6-12 meses e 12+ meses), opcoes de filtro e KPIs."""
    ref = hoje or date.today()
    filtros_norm = filtros or {}
    if last_vendor_map is None:
        last_vendor_map = _build_last_vendor_map_local(conn)

    # Se o usuario pediu explicitamente SITE em equipe ou vendedor, nao exclui SITE
    quer_site = (
        "SITE" in [str(v).strip().upper() for v in (filtros_norm.get("equipe") or [])]
        or "SITE" in [str(v).strip().upper() for v in (filtros_norm.get("vendedor") or [])]
    )
    efetivo_excluir_site = exclude_site_when_all and not quer_site

    # Mapa de nomes/tipos dos vendedores para exibir o dono atual da carteira
    vendor_info: dict[int, tuple[str, str]] = {}
    if _table_exists(conn, "vendors"):
        v_cols = _table_cols(conn, "vendors")
        tipo_col = "COALESCE(tipo, '')" if "tipo" in v_cols else "''"
        for vr in conn.execute(f"SELECT id, COALESCE(nome, '') AS nome, {tipo_col} AS tipo FROM vendors").fetchall():
            vendor_info[int(vr["id"])] = (str(vr["nome"] or "").strip(), str(vr["tipo"] or "").strip().upper())

    opcoes_vazias = {
        "vendedores": [],
        "grupos": [],
        "formatos": [],
        "papeis": [],
        "ufs": [],
        "cidades": [],
    }

    if not _table_exists(conn, "orders"):
        return {
            "tabela_6m": [],
            "tabela_12m": [],
            "opcoes": opcoes_vazias,
            "resumo": {
                "total_6m": 0,
                "total_12m": 0,
                "atingidos_6m": 0,
                "atingidos_12m": 0,
                "total_atingidos": 0,
                "potencial_total": 0.0,
            },
        }

    sql = _build_orders_query(conn)
    rows = conn.execute(sql, (ref.isoformat(),)).fetchall()

    # Agrupa por identidade comercial: datas distintas e linhas por data
    datas_por_ik: dict[str, set[date]] = defaultdict(set)
    linhas_por_ik_data: dict[tuple[str, date], list[dict[str, Any]]] = defaultdict(list)
    meta_por_ik: dict[str, dict[str, Any]] = {}

    for r in rows:
        ik = str(r["identity_key"] or "").strip()
        if not ik:
            continue

        # Determina o dono atual da identidade
        dono_vid = int(last_vendor_map.get(ik) or r["vendor_id"] or 0)
        v_nome_dono, v_tipo_dono = vendor_info.get(
            dono_vid, (str(r["vendor_nome"] or "").strip(), str(r["vendor_tipo"] or "").strip().upper())
        )
        equipe_dono = _norm_equipe(v_nome_dono, v_tipo_dono)

        if vendor_id is not None:
            if dono_vid != int(vendor_id):
                continue
        elif efetivo_excluir_site and equipe_dono == "SITE":
            continue

        dt = _parse_iso_date(r["data_emissao"])
        if dt is None or dt > ref:
            continue

        datas_por_ik[ik].add(dt)
        row_dict = dict(r)
        linhas_por_ik_data[(ik, dt)].append(row_dict)

        atual = meta_por_ik.get(ik)
        if atual is None or dt >= atual["ultima_data"]:
            cid_rep = int(r["matriz_customer_id"] or 0) or int(r["cliente_id"] or 0)
            meta_por_ik[ik] = {
                "identity_key": ik,
                "cliente_id": cid_rep,
                "cliente_nome": str(r["identity_nome"] or "Cliente").strip(),
                "cliente_codigo": str(r["cliente_codigo"] or "").strip(),
                "cidade": str(r["cidade"] or "").strip(),
                "uf": str(r["uf"] or "").strip(),
                "vendor_id": dono_vid,
                "vendor_nome": v_nome_dono or str(r["vendor_nome"] or "").strip(),
                "vendor_equipe": equipe_dono,
                "ultima_data": dt,
            }

    q_upper = (q or "").strip().upper()
    st_filter = (status_filtro or "").strip().lower()

    tabela_6m: list[dict[str, Any]] = []
    tabela_12m: list[dict[str, Any]] = []

    opt_vendedores: set[str] = set()
    opt_grupos: set[str] = set()
    opt_formatos: dict[str, int] = defaultdict(int)
    opt_papeis: set[str] = set()
    opt_ufs: set[str] = set()
    opt_cidades: set[str] = set()

    for ik, datas_set in datas_por_ik.items():
        if not datas_set:
            continue
        datas_ord = sorted(datas_set)
        ultima_data = datas_ord[-1]
        dias_sem_comprar = (ref - ultima_data).days

        if dias_sem_comprar < MIN_DIAS_6M:
            continue

        penultima_data = datas_ord[-2] if len(datas_ord) >= 2 else None
        intervalo_dias = (ultima_data - penultima_data).days if penultima_data is not None else None
        saldo_recompra = (dias_sem_comprar - intervalo_dias) if intervalo_dias is not None else None

        if intervalo_dias is None:
            recompra_status = "compra_unica"
            recompra_label = "1ª compra"
        elif saldo_recompra >= 0:
            recompra_status = "atingido"
            recompra_label = f"Passou +{saldo_recompra}d" if saldo_recompra > 0 else "No dia do ciclo"
        elif (-saldo_recompra) <= DIAS_PROXIMO_RECOMPRA:
            recompra_status = "proximo"
            recompra_label = f"Faltam {-saldo_recompra}d"
        else:
            recompra_status = "no_prazo"
            recompra_label = f"Faltam {-saldo_recompra}d"

        linhas_ultima = linhas_por_ik_data[(ik, ultima_data)]
        numeros_pedidos = sorted({str(x.get("pedido") or "").strip() for x in linhas_ultima if str(x.get("pedido") or "").strip()})
        itens = _consolidar_itens_dia(linhas_ultima)
        valor_ultima_compra = sum(it["valor_total"] for it in itens)
        qtd_total_ultima = sum(it["quantidade"] for it in itens)

        entregas_validas = [
            _parse_iso_date(x.get("entrega_pedido"))
            for x in linhas_ultima
            if _parse_iso_date(x.get("entrega_pedido")) is not None
        ]
        ultima_entrega_programada = max(entregas_validas) if len(numeros_pedidos) > 1 and entregas_validas else None

        cliente_bloqueado = all(int(x.get("cliente_bloqueado") or 0) == 1 for x in linhas_ultima)
        cliente_inativo = all(int(x.get("cliente_ativo") if x.get("cliente_ativo") is not None else 1) == 0 for x in linhas_ultima)

        if cliente_bloqueado and not mostrar_bloqueados:
            continue
        if cliente_inativo and not mostrar_inativos:
            continue

        meta = meta_por_ik[ik]
        registro = {
            "identity_key": ik,
            "cliente_id": meta["cliente_id"],
            "cliente_nome": meta["cliente_nome"],
            "cliente_codigo": meta["cliente_codigo"],
            "cidade": meta["cidade"],
            "uf": meta["uf"],
            "vendor_id": meta["vendor_id"],
            "vendor_nome": meta["vendor_nome"],
            "vendor_equipe": meta["vendor_equipe"],
            "bloqueado": cliente_bloqueado,
            "inativo": cliente_inativo,
            "ultima_data": ultima_data,
            "penultima_data": penultima_data,
            "dias_sem_comprar": dias_sem_comprar,
            "intervalo_dias": intervalo_dias,
            "saldo_recompra": saldo_recompra,
            "recompra_status": recompra_status,
            "recompra_label": recompra_label,
            "total_compras_distintas": len(datas_ord),
            "numeros_pedidos": numeros_pedidos,
            "qtd_pedidos_mesmo_dia": len(numeros_pedidos),
            "pedido_programado": len(numeros_pedidos) > 1,
            "ultima_entrega_programada": ultima_entrega_programada,
            "valor_ultima_compra": valor_ultima_compra,
            "qtd_total_ultima": qtd_total_ultima,
            "itens": itens,
        }

        # Coleta opcoes de filtro de todos os clientes elegiveis da carteira
        if meta["vendor_nome"]:
            opt_vendedores.add(meta["vendor_nome"])
        if meta["uf"] and len(meta["uf"]) == 2:
            opt_ufs.add(meta["uf"].upper())
        if meta["cidade"] and not _parece_logradouro_local(meta["cidade"]):
            opt_cidades.add(meta["cidade"])
        for it in itens:
            if it["grupo"]:
                opt_grupos.add(it["grupo"])
            if it["medida"] and it["medida"] not in ("0", "-"):
                opt_formatos[it["medida"]] += 1
            if it["papel"]:
                opt_papeis.add(it["papel"])

        if not _matches_search(registro, q_upper):
            continue
        if st_filter and registro["recompra_status"] != st_filter:
            continue
        if not _matches_filtros_extras(registro, filtros_norm):
            continue

        if dias_sem_comprar < MIN_DIAS_12M:
            tabela_6m.append(registro)
        else:
            tabela_12m.append(registro)

    tabela_6m.sort(key=_chave_ordenacao)
    tabela_12m.sort(key=_chave_ordenacao)

    atingidos_6m = sum(1 for c in tabela_6m if c["recompra_status"] == "atingido")
    atingidos_12m = sum(1 for c in tabela_12m if c["recompra_status"] == "atingido")
    potencial_total = sum(c["valor_ultima_compra"] for c in tabela_6m) + sum(c["valor_ultima_compra"] for c in tabela_12m)

    opcoes = {
        "vendedores": sorted(opt_vendedores, key=lambda s: s.upper()),
        "grupos": sorted(opt_grupos, key=lambda s: s.upper()),
        "formatos": [k for k, _ in sorted(opt_formatos.items(), key=lambda kv: (-kv[1], kv[0].upper()))],
        "papeis": sorted(opt_papeis, key=lambda s: s.upper()),
        "ufs": sorted(opt_ufs),
        "cidades": sorted(opt_cidades, key=lambda s: s.upper()),
    }

    return {
        "tabela_6m": tabela_6m,
        "tabela_12m": tabela_12m,
        "opcoes": opcoes,
        "resumo": {
            "total_6m": len(tabela_6m),
            "total_12m": len(tabela_12m),
            "atingidos_6m": atingidos_6m,
            "atingidos_12m": atingidos_12m,
            "total_atingidos": atingidos_6m + atingidos_12m,
            "potencial_total": potencial_total,
        },
    }
