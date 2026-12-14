"""Helpers de dados cadastrais, ultima compra e serie mensal do Perfil do Cliente."""

from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime
from typing import Any, Optional

from crm_npd.services.atacar_clientes import _consolidar_itens_dia, _parse_iso_date, _table_cols


_MESES_ABREV = {
    1: "Jan",
    2: "Fev",
    3: "Mar",
    4: "Abr",
    5: "Mai",
    6: "Jun",
    7: "Jul",
    8: "Ago",
    9: "Set",
    10: "Out",
    11: "Nov",
    12: "Dez",
}


def formatar_condicao_pagamento(raw: Any) -> str:
    """Formata PGTO do Sisplan (ex.: '0' -> 'À vista', '30 45 60' -> '30 / 45 / 60 dias')."""
    txt = str(raw or "").strip()
    if not txt:
        return ""
    if re.fullmatch(r"[\d\s/.,-]+", txt):
        tokens = re.findall(r"\d+", txt)
        prazos: list[str] = []
        for tok in tokens:
            if len(tok) > 3:
                # Sisplan as vezes concatena prazos de 3 digitos sem espaco (ex: 120150180)
                for i in range(0, len(tok), 3):
                    prazos.append(str(int(tok[i : i + 3])))
            else:
                prazos.append(str(int(tok)))
        if not prazos:
            return ""
        if prazos == ["0"]:
            return "À vista"
        if len(prazos) == 1:
            return f"{prazos[0]} dias"
        return " / ".join(prazos) + " dias"
    return txt


def obter_dados_cadastrais_cliente(
    conn: sqlite3.Connection,
    cliente_id: int,
    customer_ids: list[int],
) -> dict[str, Any]:
    """Retorna CNPJ, IE, Razao Social, Endereco, Telefone, Email, Contato e status Sisplan."""
    cols = _table_cols(conn, "customers")

    def _sel(col: str, default: str = "''") -> str:
        return f"COALESCE({col}, {default}) AS {col}" if col in cols else f"{default} AS {col}"

    ids = list(dict.fromkeys([int(cliente_id)] + [int(x) for x in (customer_ids or []) if int(x) > 0]))
    ph = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"""
        SELECT
            id,
            COALESCE(codigo, '') AS codigo,
            COALESCE(nome, '') AS nome,
            {_sel('fantasia')},
            {_sel('cnpj')},
            {_sel('ie')},
            {_sel('razao_social')},
            {_sel('endereco')},
            {_sel('telefone')},
            {_sel('email')},
            {_sel('contato')},
            {_sel('cidade')},
            {_sel('uf')},
            {_sel('bloqueado', '0')},
            {_sel('ativo_sisplan', '1')}
        FROM customers
        WHERE id IN ({ph})
        ORDER BY CASE WHEN id = ? THEN 0 ELSE 1 END, id ASC
        """,
        [*ids, int(cliente_id)],
    ).fetchall()

    def _primeiro(campo: str) -> str:
        for r in rows:
            val = str(r[campo] or "").strip()
            if val:
                return val
        return ""

    principal = rows[0] if rows else None
    razao = _primeiro("razao_social") or _primeiro("nome")
    cidade = _primeiro("cidade")
    uf = _primeiro("uf").upper()
    endereco = _primeiro("endereco")
    if not endereco and (cidade or uf):
        endereco = f"{cidade}/{uf}" if (cidade and uf) else (cidade or uf)

    bloqueado = bool(int(principal["bloqueado"] or 0) == 1) if principal else False
    inativo = bool(int(principal["ativo_sisplan"] if principal["ativo_sisplan"] is not None else 1) == 0) if principal else False

    return {
        "codigo": _primeiro("codigo"),
        "razao_social": razao,
        "fantasia": _primeiro("fantasia") or _primeiro("nome"),
        "cnpj": _primeiro("cnpj"),
        "ie": _primeiro("ie"),
        "endereco": endereco,
        "telefone": _primeiro("telefone"),
        "email": _primeiro("email"),
        "contato": _primeiro("contato"),
        "cidade": cidade,
        "uf": uf,
        "bloqueado": bloqueado,
        "inativo": inativo,
    }


def obter_ultima_compra_detalhada(
    conn: sqlite3.Connection,
    customer_ids: list[int],
    hoje: Optional[date] = None,
) -> Optional[dict[str, Any]]:
    """Retorna detalhes da ultima compra (itens + forma/condicao de pagamento) da identidade."""
    if not customer_ids:
        return None
    ref = hoje or date.today()
    ph = ",".join("?" for _ in customer_ids)

    o_cols = _table_cols(conn, "orders")
    if o_cols:
        def _oc(col: str, default: str = "''") -> str:
            return f"COALESCE(o.{col}, {default})" if col in o_cols else default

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

        max_row = conn.execute(
            f"""
            SELECT MAX(date(o.data_emissao)) AS max_dt
            FROM orders o
            WHERE o.cliente_id IN ({ph})
              AND o.data_emissao IS NOT NULL
              AND date(o.data_emissao) <= date(?)
              AND TRIM(COALESCE(o.pedido, '')) <> ''
              {' '.join(filtros_extra)}
            """,
            [*customer_ids, ref.isoformat()],
        ).fetchone()

        max_dt = _parse_iso_date(max_row["max_dt"]) if max_row else None
        if max_dt is not None:
            linhas = conn.execute(
                f"""
                SELECT
                    TRIM(COALESCE(o.pedido, '')) AS pedido,
                    date(o.data_emissao) AS data_emissao,
                    COALESCE(o.quantidade, 0) AS quantidade,
                    {_oc('preco_ref', '0')} AS preco_ref,
                    COALESCE(NULLIF({_oc('valor_item_ref', '0')}, 0), o.valor, 0) AS valor_total,
                    {_oc('produto_ref')} AS produto_ref,
                    {_oc('medida_ref')} AS medida_ref,
                    {_oc('grupo_ref')} AS grupo_ref,
                    {_oc('papel_ref')} AS papel_ref,
                    {_oc('condicao_entrega')} AS condicao_entrega,
                    {_oc('entrega_pedido')} AS entrega_pedido,
                    {_oc('forma_pagamento')} AS forma_pagamento,
                    {_oc('condicao_pagamento')} AS condicao_pagamento,
                    {_oc('comprador_ref')} AS comprador_ref,
                    COALESCE(v.nome, {_oc('vendor_nome_ref')}, '') AS vendedor
                FROM orders o
                LEFT JOIN vendors v ON v.id = o.vendor_id
                WHERE o.cliente_id IN ({ph})
                  AND date(o.data_emissao) = date(?)
                  AND TRIM(COALESCE(o.pedido, '')) <> ''
                  {' '.join(filtros_extra)}
                ORDER BY o.pedido ASC, o.id ASC
                """,
                [*customer_ids, max_dt.isoformat()],
            ).fetchall()

            if linhas:
                linhas_dict = [dict(r) for r in linhas]
                itens = _consolidar_itens_dia(linhas_dict)
                numeros_pedidos = sorted({str(r["pedido"]).strip() for r in linhas_dict if str(r["pedido"]).strip()})
                formas = list(dict.fromkeys(str(r["forma_pagamento"] or "").strip() for r in linhas_dict if str(r["forma_pagamento"] or "").strip()))
                conds_pag = list(dict.fromkeys(
                    formatar_condicao_pagamento(r["condicao_pagamento"])
                    for r in linhas_dict
                    if formatar_condicao_pagamento(r["condicao_pagamento"])
                ))
                conds_ent = list(dict.fromkeys(str(r["condicao_entrega"] or "").strip() for r in linhas_dict if str(r["condicao_entrega"] or "").strip()))
                vendedores = list(dict.fromkeys(str(r["vendedor"] or "").strip() for r in linhas_dict if str(r["vendedor"] or "").strip()))
                compradores = list(dict.fromkeys(str(r["comprador_ref"] or "").strip() for r in linhas_dict if str(r["comprador_ref"] or "").strip()))
                entregas = [_parse_iso_date(r.get("entrega_pedido")) for r in linhas_dict if _parse_iso_date(r.get("entrega_pedido")) is not None]
                return {
                    "origem": "pedido",
                    "data": max_dt,
                    "data_fmt": max_dt.strftime("%d/%m/%Y"),
                    "dias": (ref - max_dt).days,
                    "valor_total": sum(it["valor_total"] for it in itens),
                    "numeros_pedidos": numeros_pedidos,
                    "qtd_pedidos": len(numeros_pedidos),
                    "pedido_programado": len(numeros_pedidos) > 1,
                    "ultima_entrega": max(entregas).strftime("%d/%m/%Y") if (len(numeros_pedidos) > 1 and entregas) else "",
                    "forma_pagamento": " · ".join(formas),
                    "condicao_pagamento": " · ".join(conds_pag),
                    "condicao_entrega": " · ".join(conds_ent),
                    "vendedor": ", ".join(vendedores),
                    "comprador": ", ".join(compradores),
                    "itens": itens,
                }

    # Fallback para invoices caso o cliente so tenha notas
    i_cols = _table_cols(conn, "invoices")
    if i_cols:
        max_inv = conn.execute(
            f"""
            SELECT MAX(date(i.data_emissao)) AS max_dt
            FROM invoices i
            WHERE i.cliente_id IN ({ph})
              AND i.data_emissao IS NOT NULL
              AND date(i.data_emissao) <= date(?)
            """,
            [*customer_ids, ref.isoformat()],
        ).fetchone()
        max_dt = _parse_iso_date(max_inv["max_dt"]) if max_inv else None
        if max_dt is not None:
            def _ic(col: str, default: str = "''") -> str:
                return f"COALESCE(i.{col}, {default})" if col in i_cols else default

            inv_rows = conn.execute(
                f"""
                SELECT
                    TRIM(COALESCE(i.numero, '')) AS pedido,
                    COALESCE(i.quantidade, 0) AS quantidade,
                    {_ic('preco_ref', '0')} AS preco_ref,
                    COALESCE(i.valor, 0) AS valor_total,
                    {_ic('produto')} AS produto_ref,
                    {_ic('medida_ref')} AS medida_ref,
                    {_ic('grupo_ref')} AS grupo_ref,
                    {_ic('papel_ref')} AS papel_ref,
                    COALESCE(v.nome, {_ic('vendor_nome_ref')}, '') AS vendedor
                FROM invoices i
                LEFT JOIN vendors v ON v.id = i.vendor_id
                WHERE i.cliente_id IN ({ph})
                  AND date(i.data_emissao) = date(?)
                """,
                [*customer_ids, max_dt.isoformat()],
            ).fetchall()
            if inv_rows:
                linhas_dict = [dict(r) for r in inv_rows]
                itens = _consolidar_itens_dia(linhas_dict)
                numeros = sorted({str(r["pedido"]).strip() for r in linhas_dict if str(r["pedido"]).strip()})
                vendedores = list(dict.fromkeys(str(r["vendedor"] or "").strip() for r in linhas_dict if str(r["vendedor"] or "").strip()))
                return {
                    "origem": "nota",
                    "data": max_dt,
                    "data_fmt": max_dt.strftime("%d/%m/%Y"),
                    "dias": (ref - max_dt).days,
                    "valor_total": sum(it["valor_total"] for it in itens),
                    "numeros_pedidos": numeros,
                    "qtd_pedidos": len(numeros),
                    "pedido_programado": False,
                    "ultima_entrega": "",
                    "forma_pagamento": "",
                    "condicao_pagamento": "",
                    "condicao_entrega": "",
                    "vendedor": ", ".join(vendedores),
                    "comprador": "",
                    "itens": itens,
                }
    return None


def obter_serie_recompra_mensal(
    conn: sqlite3.Connection,
    customer_ids: list[int],
    limite_meses: int = 18,
    hoje: Optional[date] = None,
) -> tuple[list[str], list[float]]:
    """Agrupa compras por mes e ano (ex.: 'Set\\n2025') para o grafico Ritmo de recompra."""
    if not customer_ids:
        return [], []
    ref = hoje or date.today()
    ph = ",".join("?" for _ in customer_ids)

    rows = conn.execute(
        f"""
        SELECT strftime('%Y-%m', i.data_emissao) AS ym,
               COALESCE(SUM(COALESCE(i.valor, 0)), 0) AS val
        FROM invoices i
        WHERE i.cliente_id IN ({ph})
          AND i.data_emissao IS NOT NULL
          AND date(i.data_emissao) <= date(?)
        GROUP BY ym
        ORDER BY ym DESC
        LIMIT ?
        """,
        [*customer_ids, ref.isoformat(), int(limite_meses)],
    ).fetchall()

    if not rows:
        rows = conn.execute(
            f"""
            SELECT strftime('%Y-%m', o.data_emissao) AS ym,
                   COALESCE(SUM(COALESCE(o.valor, 0)), 0) AS val
            FROM orders o
            WHERE o.cliente_id IN ({ph})
              AND o.data_emissao IS NOT NULL
              AND date(o.data_emissao) <= date(?)
            GROUP BY ym
            ORDER BY ym DESC
            LIMIT ?
            """,
            [*customer_ids, ref.isoformat(), int(limite_meses)],
        ).fetchall()

    rows_asc = list(reversed(rows))
    labels: list[str] = []
    values: list[float] = []
    for r in rows_asc:
        ym = str(r["ym"] or "").strip()
        if len(ym) != 7 or "-" not in ym:
            continue
        try:
            ano, mes = int(ym[:4]), int(ym[5:7])
        except ValueError:
            continue
        labels.append(f"{_MESES_ABREV.get(mes, f'{mes:02d}')}\n{ano}")
        values.append(float(r["val"] or 0.0))
    return labels, values
