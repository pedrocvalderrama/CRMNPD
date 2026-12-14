from __future__ import annotations
import importlib
import logging
import os
from .logging_conf import configurar_logging
from .migrations import aplicar_migracoes
from .patches import patch_legacy_runtime, refresh_runtime_version
from .settings import aplicar_env
from .web.erros import registrar_handlers

logger = logging.getLogger(__name__)


def create_app():
    # A chave que assina o cookie precisa existir antes de importar/criar o app.
    # Antes o .env era aplicado somente depois do import e o Flask podia ficar
    # usando a chave fallback, invalidando sessões entre formas de inicialização.
    aplicar_env()
    legacy = importlib.import_module('crm_npd.legacy_monolith')
    configured_secret = os.environ.get("CRM_NPD_SECRET", "crm_npd_secret_key_change_me")
    legacy.SECRET_KEY = configured_secret
    legacy.app.secret_key = configured_secret
    if getattr(legacy.app, "_bootstrap_completed", False) or getattr(legacy.app, "_got_first_request", False):
        return legacy.app
    configurar_logging()
    legacy = importlib.import_module('crm_npd.legacy_monolith')
    patch_legacy_runtime(legacy)
    legacy.init_db()
    ml_subida_ok = False
    with legacy.conectar() as conn:
        legacy.ensure_users_schema(conn)
        aplicar_migracoes(conn)
        try:
            legacy.force_site_vendor_types(conn)
        except Exception:
            logger.exception("falha ao forcar tipos SITE dos vendedores")
        _primeira_carga_fdb(legacy, conn)
        ml_subida_ok = _primeira_carga_ml_sheets(conn)
    legacy.ensure_admin_seed()
    registrar_handlers(legacy.app)
    from .web.blueprints import registrar_blueprints
    from .web.relatorios import registrar_rotas
    registrar_blueprints(legacy.app)
    registrar_rotas(legacy)
    refresh_runtime_version(legacy)
    legacy.app._bootstrap_completed = True
    try:
        from crm_npd.sync.cdc import iniciar_cdc_em_background
        from crm_npd.sync.fonte import usando_firebird

        if usando_firebird():
            iniciar_cdc_em_background()
        else:
            logger.info("modo local: somente SQLite; ouvinte CDC desligado")
    except Exception:
        logger.exception("nao foi possivel iniciar o ouvinte CDC do Sisplan")
    try:
        from crm_npd.sync.mercado_livre_sheets import iniciar_sync_ml_em_background

        iniciar_sync_ml_em_background(ja_verificou_na_subida=ml_subida_ok)
    except Exception:
        logger.exception("nao foi possivel iniciar o ouvinte da planilha notas_ml")
    return legacy.app


def _primeira_carga_ml_sheets(conn) -> bool:
    """Verifica na subida do sistema se entraram notas na planilha `notas_ml`."""
    try:
        from crm_npd.sync.mercado_livre_sheets import verificar_planilha_ml_na_subida

        res = verificar_planilha_ml_na_subida(conn)
        return res is not None
    except Exception:
        logger.warning(
            "verificacao inicial da planilha notas_ml falhou; o ouvinte de 60s tentara novamente",
            exc_info=True,
        )
        return False


def _primeira_carga_fdb(legacy, conn) -> None:
    """Recarrega o FDB se a base for antiga, de outro alvo, ou ainda nao for Firebird.

    A copia local de ontem nao serve no servidor: o ouvinte so le log novo.
    Com CRM_NPD_FONTE=sqlite (run_local.bat) nao abre o Sisplan.
    """
    from crm_npd.repositories.firebird.conexao import descricao_conexao, disponivel
    from crm_npd.sync.cdc import deve_recarregar_na_subida
    from crm_npd.sync.etl import sincronizar_crm, sincronizar_pagamentos_pedidos, sincronizar_status_entidades
    from crm_npd.sync.fonte import usando_firebird

    if not usando_firebird():
        logger.info("modo local: somente SQLite; Sisplan nao sera lido")
        return
    if not disponivel():
        logger.error("Sisplan indisponivel; configure host/porta/FDB no .env conforme o manual de acesso.")
        return
    origem = (legacy.get_setting(conn, "sisplan_origem", "") or "").strip()
    synced = (legacy.get_setting(conn, "sisplan_snapshot_synced_at", "") or "").strip()
    alvo_salvo = (legacy.get_setting(conn, "sisplan_database", "") or "").strip()
    alvo_atual = descricao_conexao()
    modo = os.environ.get("SISPLAN_SYNC_ON_START", "stale")
    if not deve_recarregar_na_subida(
        origem=origem,
        synced_at=synced,
        alvo_salvo=alvo_salvo,
        alvo_atual=alvo_atual,
        modo=modo,
    ):
        logger.info("carga FDB em dia (%s); ouvinte assume o restante", synced or "sem data")
        if not (legacy.get_setting(conn, "sisplan_perfil_cliente_synced_at", "") or "").strip():
            try:
                sincronizar_status_entidades(conn)
                sincronizar_pagamentos_pedidos(conn)
                legacy.set_setting(conn, "sisplan_perfil_cliente_synced_at", legacy.now_iso())
                conn.commit()
            except Exception:
                logger.exception("sync.perfil_cliente na subida falhou")
        return
    logger.info(
        "carga completa do Sisplan antes do ouvinte (origem=%s synced=%s alvo=%s)",
        origem or "?",
        synced or "nunca",
        alvo_atual,
    )
    try:
        sincronizar_crm(conn)
    except Exception:
        logger.exception(
            "carga completa falhou; o Flask sobe, mas os numeros podem estar desatualizados. "
            "Confira se C:\\Sisplan\\Base\\14215F.FDB existe no host %s e se a porta 3051 responde.",
            alvo_atual,
        )

